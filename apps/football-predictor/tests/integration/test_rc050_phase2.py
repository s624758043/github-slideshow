import json
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from app.application import rc050_phase2 as phase2
from app.application import rc050_phase2_metrics as metrics
from app.application import rc050_phase2_storage as storage
from app.application import rc050_source_evidence as upstream
from app.application.rc050_config import ARMS
from app.application.rc050_inputs import IDENTITY, canonical, digest, iso
from scripts import v050_rc_phase2 as runner
from scripts.v050_rc_phase2_smoke import LOCK_AT, fixture, result, setup, stage


def test_default_off_command_never_reads_registration(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("FOOTBALL_RC050_ENABLED", raising=False)
    assert runner.main(["run-task", "--task", "sync", "--registration", str(tmp_path / "missing")]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "DISABLED", "task": "sync"}
    assert runner.main(["windows-capture-preflight", "--registration", str(tmp_path / "missing")]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "DISABLED"}
    assert not list(tmp_path.iterdir())


def test_source_and_phase2_clis_share_the_synthetic_receipt_contract(tmp_path):
    scripts = Path(runner.__file__).resolve().parent
    upstream_result = subprocess.run(
        [sys.executable, str(scripts / "v050_rc_sources.py"), "smoke", "--inbox", str(tmp_path)],
        check=True, capture_output=True, text=True,
    )
    receipt = json.loads(upstream_result.stdout)
    assert receipt["normalized_rows"] == {"fixtures": 1, "history": 1, "results": 1}
    downstream_result = subprocess.run(
        [sys.executable, str(scripts / "v050_rc_phase2_smoke.py"), "--source-manifest", receipt["manifest"],
         "--expected-manifest-sha256", receipt["manifest_sha256"]],
        check=True, capture_output=True, text=True,
    )
    output = json.loads(downstream_result.stdout)
    assert output["manifest_sha256"] == receipt["manifest_sha256"]
    assert output["normalized_inputs"]["fixtures"] == output["normalized_inputs"]["history"] == 1
    assert output["prediction"]["counts"] == {"missed_no_backfill": 1}
    assert output["target_result_status"] == "NO_FROZEN_PREDICTION"
    assert output["formal_sample_count"] == 0


def test_launch_requires_storage_source_proof_and_task_principal(tmp_path, monkeypatch):
    now = LOCK_AT
    root, landing, trust = (tmp_path / name for name in ("data", "landing", "independent"))
    for path in (root, landing, trust):
        path.mkdir()
    marker = storage.init_storage(root, mode="formal", storage_id="test-formal")
    registry = tmp_path / "catalogue.json"
    registry.write_bytes(storage.REGISTRY.read_bytes())
    catalogue = upstream.load_registry(registry)
    candidates = catalogue["candidates"][:8]
    monkeypatch.setattr(storage, "REGISTRY", registry)
    good_sid = "S-1-5-21-1-2-3-1001"
    separate_sid = "S-1-5-21-1-2-3-1002"
    monkeypatch.setattr(storage, "windows_sid", lambda: good_sid)
    sources = []
    for i, candidate in enumerate(candidates):
        source = {**{k: candidate[k] for k in ("country", "league_id", "source_name")},
                  "hosts": [upstream.official_host(candidate["official_url"])], "status": "qualified"}
        proof = {**source, "schema": "rc050-phase2-qualification-v1",
                 "verified_at": iso(now - timedelta(minutes=5)), "evidence_references": ["test-only"],
                 "verified_fields": dict.fromkeys(catalogue["required_fields"], "test-only")}
        sha = storage.obj_sha(proof)
        if i < 7:
            storage.put_json(trust / "qualifications" / f"{sha}.json", proof)
        sources.append({**source, "qualification_evidence_sha256": sha})
    reg = {
        "schema": "rc050-phase2-registration-v1", "mode": "formal", "launch_authorized": True,
        "registration_id": "approval-test", "approved_at": iso(now - timedelta(hours=1)),
        "valid_until": iso(now + timedelta(hours=1)), "runtime_sha256": storage.obj_sha(storage.runtime_manifest()),
        "source_registry_sha256": digest(registry.read_bytes()),
        "storage": {"root": str(root), "marker_sha256": marker["marker_sha256"],
                    "landing_root": str(landing), "trust_root": str(trust)},
        "qualified": sources, "tasks": {task: {"authorized": True,
                                               "windows_sid": separate_sid if task == "predict" else good_sid}
                                        for task in storage.TASKS},
    }
    registration = tmp_path / "authorization.json"

    def set_registration(doc):
        content = storage.json_bytes(doc)
        registration.write_bytes(content)
        monkeypatch.setenv("FOOTBALL_RC050_AUTH_SHA256", digest(content))

    set_registration(reg)
    with pytest.raises(ValueError, match="PRINCIPAL_MISMATCH"):
        storage.authorize(registration, "predict", now)
    with pytest.raises(FileNotFoundError):
        storage.authorize(registration, "sync", now)
    storage.put_json(trust / "qualifications" / f"{sha}.json", proof)
    assert len(storage.authorize(registration, "sync", now)[3]) == 8
    set_registration({**reg, "qualified": []})
    with pytest.raises(ValueError, match="AT_LEAST_ONE_QUALIFIED"):
        storage.authorize(registration, "sync", now)
    set_registration({**reg, "qualified": sources[:1]})
    assert len(storage.authorize(registration, "sync", now)[3]) == 1
    with pytest.raises(ValueError, match="CAPTURE_NOT_EXPLICITLY_AUTHORIZED"):
        storage.authorize(registration, "sync", now, windows_capture=True)
    tasks = {task: {"authorized": task == "sync", "windows_sid": good_sid if task == "sync" else None}
             for task in storage.TASKS}
    windows = {"country": "TEST", "league_id": "example", "source_name": "sporttery_windows",
               "hosts": ["www.sporttery.cn"], "status": "qualified"}
    proof = {**windows, "schema": "rc050-phase2-qualification-v1",
             "verified_at": iso(now - timedelta(minutes=5)), "evidence_references": ["test-only"],
             "verified_fields": dict.fromkeys(catalogue["required_fields"], "test-only")}
    windows_sha = storage.obj_sha(proof)
    storage.put_json(trust / "qualifications" / f"{windows_sha}.json", proof)
    set_registration({**reg, "qualified": [{**windows, "qualification_evidence_sha256": windows_sha}],
                      "tasks": tasks, "windows_capture": {"authorized": True, "source_id": "zqszsc-page"}})
    before_audit_files = sorted((root / "manifests/authorizations").glob("*.json"))
    assert len(storage.authorize(registration, "sync", now, windows_capture=True)[3]) == 1
    assert sorted((root / "manifests/authorizations").glob("*.json")) == before_audit_files
    with pytest.raises(ValueError, match="TASK_NOT_AUTHORIZED"):
        storage.authorize(registration, "predict", now)
    set_registration(reg)
    registration.write_bytes(registration.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="AUTHORIZATION_SHA256_MISMATCH"):
        storage.authorize(registration, "sync", now)


def test_staging_hashes_bind_capture_and_ingest_is_write_once(tmp_path):
    run, landing, trust, qualified, lock = setup(tmp_path, leagues=("L1",))
    issue = LOCK_AT + timedelta(days=1)
    m = fixture("L1", "identity", issue + timedelta(hours=2))
    pack = stage(landing, trust, "fixture", issue, fixtures=[m])
    raw = next((pack / "evidence/raw").glob("*"))
    original = raw.read_bytes()
    raw.write_bytes(original + b"x")
    with pytest.raises(ValueError, match="RECEIPT_HASH_MISMATCH"):
        phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=issue)
    raw.write_bytes(original)
    assert phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=issue)["new"] == 1
    assert phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=issue)["new"] == 0
    assert phase2.fixtures(run) == phase2.fixtures(run)
    accepted = run / "fixtures/accepted/fixtures/fixture.json"
    body = storage.load_json(accepted)
    with pytest.raises(ValueError, match="IMMUTABLE_ARTIFACT_CONFLICT"):
        storage.put_json(accepted, {**body, "rows": []})
    accepted.write_text(canonical({**body, "rows": []}))
    with pytest.raises(ValueError, match="ACCEPTED_INPUT_HASH_CHANGED"):
        phase2.predict(run, lock, lambda: issue, qualified)


def test_synthetic_capture_is_not_formal_and_missing_completion_does_not_settle(tmp_path):
    run, landing, trust, qualified, lock = setup(tmp_path)
    issue = LOCK_AT + timedelta(days=1)
    target = fixture("L1", "target", issue + timedelta(hours=2))
    after = issue + timedelta(hours=7)
    unfinished = {**result(target, (2, 1), (1, 0)), "completed_at": ""}
    stage(landing, trust, "blocked-target", after, results=[unfinished])
    with pytest.raises(ValueError, match="FORMAL_SOURCE_OR_CAPTURE_METHOD_UNQUALIFIED"):
        phase2.sync(run, landing, trust, qualified=qualified, lock={**lock, "mode": "formal"}, now=after)
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=after)
    assert phase2.results(run, lock, lambda: after, qualified)["counts"]["accepted"] == 0
    persisted = storage.load_json(run / "settlements/batches/blocked-target.json")
    assert persisted["actuals"] == []
    assert persisted["rejected"][0]["reason"] == "MISSING_OR_AMBIGUOUS_COMPLETED_AT"


def test_forecast_does_not_read_settlement_state_or_invent_postkick_ht(tmp_path, monkeypatch):
    run, landing, trust, qualified, lock = setup(tmp_path)
    issue = LOCK_AT + timedelta(days=1)
    targets = [fixture("L1", name, issue + timedelta(hours=i)) for name, i in [("due", 2), ("missed", -1)]]
    hist = [result(fixture("L1", str(i), issue - timedelta(days=i+1)), (2, 1),
                   (1, 0) if i < 29 else (None, None)) for i in range(31)]
    stage(landing, trust, "schedule", issue - timedelta(hours=2), fixtures=targets, history=hist)
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=issue)
    phase2.fixtures(run)
    with monkeypatch.context() as blocked:
        def must_not_open(*args, **kwargs):
            pytest.fail("prediction accessed result-state DB")
        blocked.setattr(phase2, "state", must_not_open)
        counts = phase2.predict(run, lock, lambda: issue, qualified)["counts"]
    assert counts == {"frozen": 1, "missed_no_backfill": 1}
    pred = phase2._forecasts(run, lock)
    only = next(iter(pred.values()))
    assert set(only["features"]) == phase2.ORDINARY_FEATURES
    assert "htft" not in only["features"]
    snapshot = storage.load_json(run / "ledger/snapshots" / f"{only['snapshot_sha256']}.json")
    assert only["key"] not in {row["key"] for row in snapshot["history"]}
    assert all("ht_home" not in row and "ht_away" not in row for row in snapshot["history"])
    post = issue + timedelta(hours=6)
    stage(landing, trust, "official-label-shaped-synthetic", post,
          results=[result(one, (2, 1), (1, 0)) for one in targets])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    assert phase2.results(run, lock, lambda: post, qualified)["counts"]["accepted"] == 1
    assert phase2._forecasts(run, lock) == pred
    out = phase2.evaluate(run, lock, qualified)
    assert out["lines"]["hda"]["observed"]["matches"] == 1
    assert "htft" not in out["lines"]
    assert set(out["lines"]) == set(phase2.ORDINARY_LINES)
    assert all("metrics" not in line for line in out["lines"].values())


def test_first_crossing_transaction_recovers_on_failed_leaf_seal(tmp_path, monkeypatch):
    # Small injected gates exercise transaction failure, not the formal thresholds.
    small_policy = phase2.load_policy()
    for line in small_policy["lines"]:
        small_policy["lines"][line] = {"matches": 1, "leagues": 1, "months": 1}
    monkeypatch.setattr(phase2, "load_policy", lambda: small_policy)
    run, landing, trust, qualified, lock = setup(tmp_path, leagues=("L1",))
    issue = LOCK_AT + timedelta(days=1)
    upcoming = fixture("L1", "candidate", issue + timedelta(hours=3))
    history = [result(fixture("L1", str(i), issue - timedelta(days=i+1)), (2, 1), (1, 0)) for i in range(31)]
    stage(landing, trust, "fixture", issue - timedelta(minutes=5), fixtures=[upcoming], history=history)
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=issue)
    phase2.fixtures(run)
    phase2.predict(run, lock, lambda: issue, qualified)
    after = issue + timedelta(hours=6)
    stage(landing, trust, "settle", after, results=[result(upcoming, (2, 1), (None, None))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=after)
    original = metrics.members

    def fail(line, *args, **kwargs):
        if line == "score":
            raise RuntimeError("interrupted during seal")
        return original(line, *args, **kwargs)

    with monkeypatch.context() as broken:
        broken.setattr(metrics, "members", fail)
        with pytest.raises(RuntimeError, match="interrupted"):
            phase2.results(run, lock, lambda: after, qualified)
    with storage.state(run, readonly=True) as db:
        assert db.execute("SELECT COUNT(*) FROM batches").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM line_seals").fetchone()[0] == 0
    phase2.results(run, lock, lambda: after, qualified)
    before = phase2.evaluate(run, lock, qualified)
    assert "htft" not in before["lines"]
    assert {line: x["status"] for line, x in before["lines"].items()} == {
        "hda": "EVALUATED", "score": "EVALUATED", "totals": "EVALUATED"
    }, {line: x.get("exclusions") for line, x in before["lines"].items()}
    after += timedelta(days=1)
    expanded = {**qualified, ("SYNTHETIC", "L2", "synthetic_phase2"): {"status": "synthetic_only", "hosts": []}}
    assert phase2.anchor(run, qualified=expanded, mode="synthetic", authorization=digest(b"append L2"),
                         runtime=lock["runtime"], now=after) == lock
    qualified = expanded
    stage(landing, trust, "label-correction", after,
          results=[result(upcoming, (1, 1), (1, 0), known_at=after)])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=after)
    phase2.results(run, lock, lambda: after, qualified)
    final = phase2.evaluate(run, lock, qualified)
    assert "htft" not in final["lines"]
    assert all(final["lines"][line] == before["lines"][line] for line in ("hda", "score", "totals"))
    with storage.state(run) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO line_seals VALUES('htft','{}')")
    assert final["formal_sample_count"] == 0
    with storage.state(run) as db, pytest.raises(sqlite3.IntegrityError, match="immutable"):
        db.execute("UPDATE line_seals SET body='{}'")


def test_500_results_from_only_seven_qualified_leagues_do_not_seal(tmp_path, monkeypatch):
    run, landing, trust, qualified, lock = setup(tmp_path)
    home_probs = {"H": 0.60, "D": 0.2, "A": 0.2}
    available = LOCK_AT + timedelta(days=70)
    preds, actuals = {}, []
    for i in range(500):
        kickoff = LOCK_AT + timedelta(days=2 + (40 if i % 2 else 0))
        target = fixture(f"L{i % 7 + 1}", str(i), kickoff)
        key = canonical([target[k] for k in IDENTITY])
        preds[key] = {"key": key, "fixture": target,
                      "cutoff": iso(kickoff - timedelta(hours=1)),
                      "source_effective_at": iso(LOCK_AT),
                      "source_authorization_sha256": "synthetic-only",
                      "features": {"elo": dict.fromkeys(ARMS, home_probs), "dc": home_probs}}
        actuals.append(result(target, (2, 1), (None, None)))
    monkeypatch.setattr(phase2, "_forecasts", lambda *args: preds)
    stage(landing, trust, "results-seven-leagues", available, results=actuals)
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=available)
    phase2.results(run, lock, lambda: available, qualified)
    hda = phase2.evaluate(run, lock, qualified)["lines"]["hda"]
    assert hda["status"] == "COLLECTING"
    assert hda["observed"] == {"matches": 500, "leagues": 7, "months": 2}
    assert "metrics" not in hda


def test_new_source_is_added_to_same_window_without_retroactive_samples(tmp_path, monkeypatch):
    run, landing, trust, first_scope, lock = setup(tmp_path, leagues=("L1",))
    effective = LOCK_AT + timedelta(days=3)
    new_key = ("SYNTHETIC", "L2", "synthetic_phase2")
    expanded = {**first_scope, new_key: {"status": "synthetic_only", "hosts": []}}
    new_auth = digest(b"synthetic independent addition")
    repeated = phase2.anchor(run, qualified=expanded, mode="synthetic", authorization=new_auth,
                             runtime=lock["runtime"], now=effective)
    assert repeated == lock
    scopes = storage.source_enrollments(run, storage.obj_sha(lock))
    assert scopes[new_key]["effective_at"] == iso(effective)
    assert scopes[new_key]["authorization_sha256"] == new_auth
    first_key = next(iter(first_scope))
    assert scopes[first_key]["effective_at"] == iso(LOCK_AT)
    with pytest.raises(ValueError, match="APPEND_ONLY"):
        phase2.anchor(run, qualified=first_scope, mode="synthetic", authorization=new_auth,
                      runtime=lock["runtime"], now=effective)
    changed = {**expanded, new_key: {"status": "different", "hosts": []}}
    with pytest.raises(ValueError, match="APPEND_ONLY"):
        phase2.anchor(run, qualified=changed, mode="synthetic", authorization=new_auth,
                      runtime=lock["runtime"], now=effective)

    previous = fixture("L2", "previous", effective - timedelta(hours=1))
    premature = fixture("L2", "premature", effective + timedelta(hours=4))
    following = fixture("L2", "following", effective + timedelta(hours=4))
    history = [result(fixture("L2", str(i), effective - timedelta(days=i+1)), (2, 1), (1, 0)) for i in range(31)]
    captured = effective - timedelta(minutes=90)
    stage(landing, trust, "new-source-fixtures", captured, fixtures=[previous, following], history=history)
    phase2.sync(run, landing, trust, qualified=expanded, lock=lock, now=effective)
    phase2.fixtures(run)
    assert phase2.predict(run, lock, lambda: effective, expanded)["counts"] == {
        "frozen": 1, "source_not_active_at_cutoff": 1
    }
    valid = phase2._forecasts(run, lock)
    [legit] = valid.values()
    # Even a supplied forecast with matching authority cannot be backdated into the new cohort.
    unsafe_key = canonical([premature[k] for k in IDENTITY])
    unsafe = {**legit, "key": unsafe_key, "fixture": premature, "cutoff": iso(effective - timedelta(seconds=1))}
    monkeypatch.setattr(phase2, "_forecasts", lambda *args: valid | {unsafe_key: unsafe})
    post = effective + timedelta(hours=7)
    stage(landing, trust, "labels", post,
          results=[result(m, (2, 1), (1, 0)) for m in (previous, premature, following)])
    phase2.sync(run, landing, trust, qualified=expanded, lock=lock, now=post)
    assert phase2.results(run, lock, lambda: post, expanded)["counts"]["accepted"] == 1
    report = phase2.evaluate(run, lock, expanded)
    assert all(row["status"] == "COLLECTING" and "metrics" not in row for row in report["lines"].values())
    assert report["lines"]["hda"]["observed"] == {"matches": 1, "leagues": 1, "months": 1}
