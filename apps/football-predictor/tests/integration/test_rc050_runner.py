import hashlib
import json
import shutil
import sqlite3
from dataclasses import asdict
from datetime import datetime, timedelta

import pytest

from app.application import rc050_config as config
from app.application import rc050_inputs as inputs
from app.application import rc050_ledger as ledger
from app.application import rc050_model as model
from scripts import v050_rc as runner
from scripts.v050_rc_smoke import ISSUE, LOCK, POST, bundle, fixture, result, smoke


def test_end_to_end_smoke_separates_actuals_and_forecasts(tmp_path):
    out = smoke(tmp_path)
    assert out["formal_sample_count"] == 0
    with ledger.ledger(tmp_path / "rc050-smoke.sqlite3") as db:
        rows = ledger.objects(db, "predictions")
        actuals = ledger.objects(db, "settlements")
        assert len(rows) == len(actuals) == 3
        assert {r["key"] for r in rows} == {r["key"] for r in actuals}
        for row in rows:
            assert tuple(sorted(row["elo"])) == tuple(sorted(config.ARMS))
            assert not set(("ft_home", "ft_away", "ht_home", "ht_away")) & row.keys()
            assert not set(("ft_home", "ft_away", "ht_home", "ht_away")) & row["fixture"].keys()
            snap = ledger.get(db, "snapshots", row["snapshot_sha256"])
            assert hashlib.sha256(inputs.canonical(snap).encode()).hexdigest() == row["snapshot_sha256"]
            assert row["key"] not in {r["key"] for r in snap["history"]}
            assert all(inputs.information_time(r) < inputs.clock(row["cutoff"]) for r in snap["history"])
            assert all(len(r["source_sha256"]) == len(r["bundle_sha256"]) == 64 for r in snap["history"])
            assert row["elo"] == model.calculate(snap["fixture"], snap["history"])["elo"]
    with ledger.ledger(tmp_path / "rc050-smoke.sqlite3", write=True) as db:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("UPDATE predictions SET body='{}'")
        db.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("INSERT OR REPLACE INTO predictions SELECT id, '{}' FROM predictions")
        db.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("DELETE FROM settlements")
    assert out["status"]["status"] == "COLLECTING"
    assert out["status"]["observed"] == {"matches": 3, "leagues": 2, "months": 1}


def test_all_elo_variants_change_exactly_one_parameter():
    _, arms, files = config.load_config()
    assert len(files) == 6
    params = {name: asdict(cfg) for name, cfg in arms}
    fixed = params.pop("production_baseline")
    assert fixed == {"k": 20, "home_points": 60, "gamma": 1, "draw_slope": 0.80}
    assert {name: {field: value for field, value in cfg.items() if value != fixed[field]}
            for name, cfg in params.items()} == {
                "shadow_elo_k25": {"k": 25}, "shadow_elo_k30": {"k": 30},
                "shadow_elo_slope060": {"draw_slope": 0.60},
                "shadow_elo_slope050": {"draw_slope": 0.50},
            }


def test_elo_reads_versioned_values_and_rejects_an_unauthorized_second_field(tmp_path):
    root = tmp_path / "configs"
    shutil.copytree(config.CONFIG_ROOT, root)
    _, original, _ = config.load_config(root)
    arm = root / "models/shadow_elo_k25.v1.json"
    values = json.loads(arm.read_bytes())
    values["elo"]["k"] = 26
    arm.write_text(json.dumps(values))
    _, changed, files = config.load_config(root)
    assert files["models/shadow_elo_k25.v1.json"]["sha256"] == inputs.digest(arm.read_bytes())
    issue = datetime.fromisoformat(ISSUE)
    target = fixture("L1", "target", issue + timedelta(hours=2))
    rows = [result(fixture("L1", str(i), issue - timedelta(days=i + 1)), (2, i % 2), (1, 0))
            for i in range(32)]
    manifest = bundle(tmp_path, "history", "results", rows, (issue - timedelta(hours=1)).isoformat())
    admitted, _, _ = inputs.read_bundle(manifest, mode="synthetic", kind="results",
                                        now=inputs.clock(ISSUE), sources={})
    a = model.calculate(target, admitted, configs=original)
    b = model.calculate(target, admitted, configs=changed)
    assert [name for name in a["elo"] if a["elo"][name] != b["elo"][name]] == ["shadow_elo_k25"]
    assert a["dc"] == b["dc"] and a["htft"] == b["htft"]
    values["elo"]["draw_slope"] = 0.60
    arm.write_text(json.dumps(values))
    with pytest.raises(ValueError, match="UNAUTHORIZED_RC_ELO_CHANGE"):
        config.load_config(root)


def test_history_strict_availability_exact_identity_and_latest_version(tmp_path):
    cutoff = inputs.clock(ISSUE)
    issue = datetime.fromisoformat(ISSUE)
    target = fixture("L1", "target", issue + timedelta(hours=2))
    target_bundle = bundle(tmp_path, "targets", "fixtures", [target], LOCK)
    target = inputs.read_bundle(target_bundle, mode="synthetic", kind="fixtures", now=cutoff, sources={})[0][0]
    h = fixture("L1", "001", issue - timedelta(hours=4))
    earlier = result(h, (1, 0), (0, 0))
    revised_at = (issue - timedelta(minutes=10)).isoformat()
    correction = {**result(h, (2, 0), (1, 0)), "available_at": revised_at}
    conflict = {**result(h, (3, 0), (1, 0)), "available_at": revised_at}
    invalid = {**result(h, (4, 1), (2, 0)), "source_match_id": "002", "completed_at": ""}
    wrong_league = {**earlier, "source_match_id": "001", "league_id": "L2"}

    def load(tag, rows, capture):
        manifest = bundle(tmp_path, tag, "results", rows, capture)
        return inputs.read_bundle(manifest, kind="results", mode="synthetic", now=cutoff, sources={})

    known, bad, _ = load("known", [earlier, invalid, wrong_league], (issue - timedelta(hours=1)).isoformat())
    assert len(known) == 2 and list(x["reason"] for x in bad) == ["MISSING_OR_AMBIGUOUS_COMPLETED_AT"]
    equal, _, _ = load("equal", [correction], ISSUE)
    admitted, ambiguous = inputs.freeze_history(target, [*known, *equal], cutoff)
    assert [(r["source_match_id"], r["ft_home"]) for r in admitted] == [("001", 1)]
    assert not ambiguous
    recent = (issue - timedelta(minutes=5)).isoformat()
    changed, _, _ = load("corrected", [correction], recent)
    admitted, _ = inputs.freeze_history(target, [*changed, *known], cutoff)
    assert [(r["source_match_id"], r["ft_home"]) for r in admitted] == [("001", 2)]
    disagrees, _, _ = load("disagrees", [conflict], recent)
    assert inputs.freeze_history(target, [*changed, *known, *disagrees], cutoff) == ([], [known[0]["key"]])


def test_elo_same_information_batch_is_order_independent_and_rating_split(tmp_path):
    issue = datetime.fromisoformat(ISSUE)
    target = fixture("L1", "target", issue + timedelta(hours=2))
    rows = [result(fixture("L1", str(i), issue - timedelta(days=i + 1)), (2, i % 3), (0, 0))
            for i in range(32)]
    path = bundle(tmp_path, "history", "results", rows, (issue - timedelta(hours=1)).isoformat())
    normalized, _, _ = inputs.read_bundle(path, mode="synthetic", kind="results",
                                          now=inputs.clock(ISSUE), sources={})
    # Force two same-time conflicting outcomes for the same teams; changing input order must
    # not turn known-at-the-same-time results into a sequential update.
    for row in normalized[-2:]:
        row["completed_at"] = normalized[0]["completed_at"]
        row["available_at"] = normalized[0]["available_at"]
    scored = model.calculate(target, normalized)
    mirrored = model.calculate(target, list(reversed(normalized)))
    assert scored == mirrored
    arms = scored["elo"]
    assert arms["shadow_elo_k30"] != arms["shadow_elo_k25"] != arms["production_baseline"]
    baseline = arms["production_baseline"]
    for name in ("shadow_elo_slope060", "shadow_elo_slope050"):
        assert arms[name]["H"] / arms[name]["A"] == pytest.approx(baseline["H"] / baseline["A"])
        assert arms[name]["D"] > baseline["D"]
    assert set(scored["htft"]) == {"single_alpha", "dual_alpha", "independent_convolution"}
    assert all(sum(p.values()) == pytest.approx(1) for p in scored["htft"].values())


def test_same_day_known_result_moves_only_elo_not_calendar_dc_or_single_alpha(tmp_path):
    issue = datetime.fromisoformat(ISSUE)
    target = fixture("L1", "target", issue + timedelta(hours=2))
    rows = [result(fixture("L1", str(i), issue - timedelta(days=i + 1)), (2, 1), (1, 0))
            for i in range(32)]
    rows.append(result(fixture("L1", "same-day", issue - timedelta(hours=4)), (0, 3), (0, 1)))
    path = bundle(tmp_path, "same_day", "results", rows, (issue - timedelta(hours=1)).isoformat())
    valid, _, _ = inputs.read_bundle(path, mode="synthetic", kind="results",
                                     now=inputs.clock(ISSUE), sources={})
    on = model.calculate(target, valid)
    off = model.calculate(target, valid[:-1])
    assert on["elo"] != off["elo"]
    assert {k: on[k] for k in ("dc", "lambdas", "htft", "total_intervals", "coverage")} == {
        k: off[k] for k in ("dc", "lambdas", "htft", "total_intervals", "coverage")
    }


def test_uppercase_source_and_raw_checksum_not_silently_repaired(tmp_path):
    issue = datetime.fromisoformat(ISSUE)
    target = {**fixture("L1", "0007", issue + timedelta(hours=2)), "source_name": "sporttery_windows"}
    path = bundle(tmp_path, "windows", "fixtures", [target], LOCK, mode="formal",
                  source="sporttery_windows", url="https://www.sporttery.cn/result",
                  capture_method="not_windows")
    options = dict(mode="formal", kind="fixtures", now=inputs.clock(ISSUE),
                   sources={("SYNTHETIC", "L1"): "sporttery_windows"})
    with pytest.raises(ValueError, match="SPORTTERY_WINDOWS_EVIDENCE_REQUIRED"):
        inputs.read_bundle(path, **options)
    spec = json.loads(path.read_text())
    spec["artifacts"][0]["capture_method"] = "windows_local"
    path.write_text(json.dumps(spec))
    rows, _, _ = inputs.read_bundle(path, **options)
    assert rows[0]["source_match_id"] == "0007"
    assert rows[0]["source_sha256"] == spec["artifacts"][0]["sha256"]
    assert rows[0]["collected_at"] == inputs.iso(inputs.clock(LOCK))
    (tmp_path / spec["artifacts"][0]["file"]).write_text("changed bytes")
    with pytest.raises(ValueError, match="SHA256_MISMATCH"):
        inputs.read_bundle(path, **options)


def test_official_jleague_card_id_mismatch_fails_closed(tmp_path):
    issue = datetime.fromisoformat(ISSUE)
    target = {**fixture("J1", "00123", issue + timedelta(hours=2)), "source_name": "jleague_data_site"}
    path = bundle(tmp_path, "jleague", "fixtures", [target], LOCK, mode="formal",
                  source="jleague_data_site", url="https://data.j-league.or.jp/SFMS02/?match_card_id=124")
    rows, bad, _ = inputs.read_bundle(path, mode="formal", kind="fixtures", now=inputs.clock(ISSUE),
                                     sources={("SYNTHETIC", "J1"): "jleague_data_site"})
    assert not rows and bad[0]["reason"] == "JLEAGUE_CARD_ID_CONFLICT"


def test_raw_30_ht_gate_and_infeasible_rho_do_not_change_production_params(tmp_path):
    issue = datetime.fromisoformat(ISSUE)
    target = fixture("L1", "target", issue + timedelta(hours=2))
    rows = [result(fixture("L1", str(i), issue - timedelta(days=i + 1)), (2, 1),
                   (1, 0) if i < 29 else (None, None)) for i in range(32)]
    path = bundle(tmp_path, "ht_gate", "results", rows, (issue - timedelta(hours=1)).isoformat())
    valid, _, _ = inputs.read_bundle(path, mode="synthetic", kind="results",
                                     now=inputs.clock(ISSUE), sources={})
    before = model.calculate(target, valid)
    assert before["htft"] is None
    assert before["coverage"]["historical_ht_available"]
    assert before["coverage"]["coverage_failure_reason"] == "HISTORICAL_HT_INSUFFICIENT"
    valid[29]["ht_home"], valid[29]["ht_away"] = 1, 0
    at_gate = model.calculate(target, valid)
    assert at_gate["coverage"]["historical_ht_raw_count"] == 30
    assert at_gate["coverage"]["historical_ht_weight_sum"] < 30
    assert len(at_gate["htft"]["single_alpha"]) == 9
    for row in valid:
        row["ft_home"] = 99
    assert model.calculate(target, valid)["prediction_failure_reason"] == "INFEASIBLE_FIXED_RHO"
    assert model.DEFAULT_PARAMS["rho"] == -0.05


def test_formal_evaluation_hidden_and_clock_override_forbidden(tmp_path, capsys):
    db = tmp_path / "rc050-formal-test.sqlite3"
    rules, arms, files = config.load_config()
    ledger.initialize(db, {"mode": "formal", "rules": rules, "code": runner._fingerprint(),
                           "config_files": files, "elo": {key: asdict(cfg) for key, cfg in arms},
                           "starts_at": "2099-01-01T00:00:00+08:00"})
    assert runner.main(["evaluate", "--db", str(db)]) == 0
    assert set(json.loads(capsys.readouterr().out)) == {"mode", "status", "starts_at", "minimum", "observed"}
    assert runner.main(["evaluate", "--db", str(db), "--synthetic-at", POST]) == 2
    assert json.loads(capsys.readouterr().err)["reason"] == "NO_CLOCK_OVERRIDE_ON_FORMAL_LEDGER"


def test_prediction_rejects_embedded_labels_and_bad_fixture_identity(tmp_path, capsys, monkeypatch):
    issue = datetime.fromisoformat(ISSUE)
    target = fixture("L1", "0007", issue + timedelta(hours=2))
    # Local fixture and actual bundles cannot be interchanged even for the same ID.
    actual = bundle(tmp_path, "result", "results", [result(target, (2, 1), (1, 0))], POST)
    with pytest.raises(ValueError, match="BUNDLE_CONTRACT_MISMATCH"):
        inputs.read_bundle(actual, mode="synthetic", kind="fixtures",
                           now=inputs.clock(POST), sources={})
    smoke(tmp_path)
    snapshot = tmp_path / "rc050-smoke.sqlite3"
    other = {**fixture("L1", "A", issue + timedelta(hours=2)), "away_team_id": "wrong-team"}
    wrong = bundle(tmp_path, "wrong", "results", [result(other, (3, 1), (1, 0))], POST)
    assert runner.main(["settle", "--db", str(snapshot), "--synthetic-at", POST,
                        "--actuals", str(wrong)]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["status"] == "ACTUAL_FIXTURE_IDENTITY_CONFLICT"
    monkeypatch.setenv("FOOTBALL_RC050_ENABLED", "1")
    changed = bundle(tmp_path, "changed", "fixtures", [other], LOCK)
    assert runner.main(["collect", "--db", str(snapshot), "--synthetic-at", POST, "--fixtures",
                        str(changed), "--history", str(tmp_path / "history-batch.json")]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["status"] == "FIXTURE_CHANGED_AFTER_FREEZE"
