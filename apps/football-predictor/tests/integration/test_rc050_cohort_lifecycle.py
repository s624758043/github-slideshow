import json
import re
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.application import rc050_evaluation as evaluation
from app.application import rc050_inputs as inputs
from app.application import rc050_ledger as ledger
from scripts import v050_rc as runner
from scripts.v050_rc_smoke import bundle, fixture, result


LOCK = "2026-12-17T17:00:00+00:00"  # Already December 18 in Beijing.
START = "2026-12-19T00:00:00+08:00"
SETTLE_AT = "2027-02-02T12:00:00+08:00"
JAN_KICKOFF = datetime.fromisoformat("2027-01-31T12:00:00+00:00")
FEB_KICKOFF = datetime.fromisoformat("2027-01-31T17:00:00+00:00")
PERFORMANCE_KEYS = {
    "hda", "htft", "interval_non_regression", "coverage", "formal_readiness",
    "log_loss", "brier", "rps", "calibration", "paired", "cohort_sha256",
}


@pytest.fixture
def cli(tmp_path, capsys, monkeypatch):
    db_path = tmp_path / "rc050-lifecycle.sqlite3"
    monkeypatch.setenv("FOOTBALL_RC050_ENABLED", "1")

    def call(command, *args, at=None, code=0, db=db_path):
        argv = [command, "--db", str(db), *map(str, args)]
        if at is not None:
            argv += ["--synthetic-at", at]
        assert runner.main(argv) == code
        out, err = capsys.readouterr()
        assert not (out if code else err)
        return json.loads(err if code else out)

    return db_path, call


def _assert_collecting(response, *, matches, leagues, months):
    assert response["status"] == "COLLECTING"
    assert response["observed"] == {"matches": matches, "leagues": leagues, "months": months}

    def check_keys(value):
        if isinstance(value, dict):
            assert PERFORMANCE_KEYS.isdisjoint(value)
            for child in value.values():
                check_keys(child)
        elif isinstance(value, list):
            for child in value:
                check_keys(child)

    check_keys(response)


def _must_not_score(*args, **kwargs):
    pytest.fail("the performance evaluator ran outside the first evaluation of a sealed cohort")


def _cohort_fixtures(n, *, leagues=8, months=2):
    # The eighth national league reuses the first league ID. Both kickoff dates
    # are in January in the source timezone (UTC); only Beijing sees February.
    return [
        {
            **fixture(f"L{i % leagues % 7}", f"{i:04d}",
                      FEB_KICKOFF if months == 2 and i % 2 else JAN_KICKOFF),
            "country": "SYNTHETIC_2" if i % leagues == 7 else "SYNTHETIC",
            "match_timezone": "UTC",
        }
        for i in range(n)
    ]


def _seed_predictions(tmp_path, db_path, matches):
    # Use the same input parser as collect to get the exact five-field identity,
    # normalized context and bundle provenance. Only model computation is bypassed.
    capture = (JAN_KICKOFF - timedelta(hours=2)).isoformat()
    fixtures_path = bundle(tmp_path, "seed-fixtures", "fixtures", matches, capture)
    fixtures, rejected, _ = inputs.read_bundle(
        fixtures_path, mode="synthetic", kind="fixtures", now=inputs.clock(capture), sources={},
    )
    assert not rejected
    hda = {"H": 0.5, "D": 0.3, "A": 0.2}
    with ledger.ledger(db_path, write=True) as db, db:
        protocol = ledger.get(db, "protocol", 1)
        protocol_sha = inputs.digest(inputs.canonical(protocol).encode())
        for match in fixtures:
            cutoff = inputs.iso(inputs.clock(match["kickoff_at"]) - timedelta(hours=1))
            snapshot_sha, _ = ledger.put(db, "snapshots", {
                "fixture": match, "cutoff": cutoff, "history_bundle_sha256": None,
                "history": [], "ambiguous_history_ids": [],
            })
            _, inserted = ledger.put(db, "predictions", {
                "key": match["key"], "fixture": match, "mode": "synthetic",
                "cutoff": cutoff, "issued_at": cutoff, "snapshot_sha256": snapshot_sha,
                "protocol_sha256": protocol_sha, "dc": hda,
                "elo": dict.fromkeys(evaluation.ELO_MODELS, hda),
                "total_intervals": {"0-1": 0.2, "2-3": 0.5, "4+": 0.3},
                "htft": dict.fromkeys(evaluation.HTFT_MODELS, dict.fromkeys(evaluation.HTFT, 1 / 9)),
                "coverage": {"historical_ht_available": True, "coverage_failure_reason": None},
            }, key=match["key"])
            assert inserted
    return [match["key"] for match in fixtures]


def _settle(tmp_path, call, tag, matches, *, at=SETTLE_AT):
    actuals = bundle(tmp_path, tag, "results", [result(m, (2, 1), (1, 0)) for m in matches], at)
    return call("settle", "--actuals", actuals, at=at)


def _evidence(db_path):
    with ledger.ledger(db_path) as db:
        return tuple(ledger.objects(db, table) for table in ("snapshots", "predictions", "settlements"))


def test_insufficient_cohort_still_collects_and_settles_after_old_deadlines(tmp_path, cli, monkeypatch):
    db_path, call = cli
    monkeypatch.setattr(evaluation, "evaluate", _must_not_score)
    protocol = call("init", "--mode", "synthetic", at=LOCK)
    assert inputs.clock(protocol["starts_at"]) == inputs.clock(START)
    assert "ends_at" not in protocol
    assert "release_at" not in protocol

    issue = datetime.fromisoformat(START) + timedelta(days=70, hours=10)
    issue_at = issue.isoformat()
    for command in ("status", "evaluate"):
        _assert_collecting(call(command, at=issue_at), matches=0, leagues=0, months=0)

    match = fixture("L1", "late-match", issue + timedelta(hours=2))
    fixtures_path = bundle(tmp_path, "late-fixture", "fixtures", [match], issue_at)
    history = [
        result(fixture("L1", f"history-{i}", issue - timedelta(days=i + 1)),
               (1 + i % 3, i % 2), (i % 2, 0))
        for i in range(32)
    ]
    history_path = bundle(tmp_path, "late-history", "results", history,
                          (issue - timedelta(hours=1)).isoformat())
    collected = call("collect", "--fixtures", fixtures_path, "--history", history_path, at=issue_at)
    assert [row["status"] for row in collected["results"]] == ["FROZEN"]
    _assert_collecting(call("status", at=issue_at), matches=0, leagues=0, months=0)
    later = (issue + timedelta(hours=6)).isoformat()
    settled = _settle(tmp_path, call, "late-actual", [match], at=later)
    assert [row["status"] for row in settled["results"]] == ["SETTLED"]
    for command in ("status", "evaluate"):
        _assert_collecting(call(command, at=later), matches=1, leagues=1, months=1)
    assert tuple(map(len, _evidence(db_path))) == (1, 1, 1)


@pytest.mark.parametrize(("leagues", "months"), [(7, 2), (8, 1)])
def test_match_minimum_alone_cannot_seal(tmp_path, cli, monkeypatch, leagues, months):
    db_path, call = cli
    monkeypatch.setattr(evaluation, "evaluate", _must_not_score)
    call("init", "--mode", "synthetic", at=LOCK)
    matches = _cohort_fixtures(500, leagues=leagues, months=months)
    _seed_predictions(tmp_path, db_path, matches)

    _settle(tmp_path, call, "insufficient-dimensions", matches)
    for command in ("status", "evaluate"):
        _assert_collecting(call(command, at=SETTLE_AT), matches=500, leagues=leagues, months=months)


def test_crossing_batch_is_sealed_in_full_not_truncated_to_first_500(tmp_path, cli, monkeypatch):
    db_path, call = cli
    monkeypatch.setattr(evaluation, "evaluate", _must_not_score)
    call("init", "--mode", "synthetic", at=LOCK)
    matches = _cohort_fixtures(502)
    keys = _seed_predictions(tmp_path, db_path, matches)
    _settle(tmp_path, call, "before-crossing", matches[:499])
    seal = _settle(tmp_path, call, "reverse-crossing", list(reversed(matches[499:])))
    assert seal["status"] == "SEALED"
    assert seal["observed"] == {"matches": 502, "leagues": 8, "months": 2}
    with ledger.ledger(db_path, write=True) as db:
        assert ledger.get(db, "cohort_seal", 1)["common_keys"] == sorted(keys)
        with pytest.raises(sqlite3.IntegrityError, match="sealed RC cohort"):
            ledger.put(db, "settlements", {"late": "must not be inserted"})


def test_first_qualifying_settlement_seals_then_evaluate_scores_once_and_caches(
    tmp_path, cli, monkeypatch,
):
    db_path, call = cli
    scorer = evaluation.evaluate
    monkeypatch.setattr(evaluation, "evaluate", _must_not_score)
    call("init", "--mode", "synthetic", at=LOCK)
    matches = _cohort_fixtures(502)
    keys = _seed_predictions(tmp_path, db_path, matches[:501])

    # An unpaired actual and unsettled predictions do not count as common matches.
    _settle(tmp_path, call, "almost", [*matches[:499], matches[501]])
    for command in ("status", "evaluate"):
        _assert_collecting(call(command, at=SETTLE_AT), matches=499, leagues=8, months=2)

    # Force the seal insert to fail once. The threshold-crossing settlement must
    # roll back with it, so a retry sees the same 499-match starting point.
    before_crossing = _evidence(db_path)
    open_ledger = ledger.ledger

    @contextmanager
    def reject_seal(path, *, write=False):
        with open_ledger(path, write=write) as db:
            if write:
                db.execute(
                    "CREATE TEMP TRIGGER fail_seal BEFORE INSERT ON cohort_seal "
                    "BEGIN SELECT RAISE(ABORT, 'forced seal failure'); END"
                )
            yield db

    crossing = bundle(tmp_path, "crossing", "results", [result(matches[499], (2, 1), (1, 0))], SETTLE_AT)
    with monkeypatch.context() as failed_write:
        failed_write.setattr(ledger, "ledger", reject_seal)
        failure = call("settle", "--actuals", crossing, at=SETTLE_AT, code=2)
    assert "forced seal failure" in failure["reason"]
    assert _evidence(db_path) == before_crossing
    _assert_collecting(call("status", at=SETTLE_AT), matches=499, leagues=8, months=2)

    sealed = call("settle", "--actuals", crossing, at=SETTLE_AT)
    assert sealed["status"] == "SEALED"
    assert re.fullmatch(r"[a-f0-9]{64}", sealed["cohort_sha256"])
    seal_sha = sealed["cohort_sha256"]
    status = call("status", at=SETTLE_AT)
    assert status["status"] == "SEALED"
    assert status["observed"] == {"matches": 500, "leagues": 8, "months": 2}
    assert status["cohort_sha256"] == seal_sha

    frozen = _evidence(db_path)
    # A new valid pre-match capture and a valid actual for an unsettled frozen
    # prediction would both modify the ledger if the post-seal guard failed.
    later = datetime.fromisoformat(SETTLE_AT) + timedelta(days=1)
    fresh_fixture = fixture("L1", "after-seal", later + timedelta(hours=1))
    fixtures_path = bundle(tmp_path, "after-seal-fixture", "fixtures", [fresh_fixture], later.isoformat())
    assert call("collect", "--fixtures", fixtures_path, at=later.isoformat())["status"] == "SEALED"
    assert _settle(tmp_path, call, "after-seal-actual", [matches[500]], at=later.isoformat())["status"] == "SEALED"
    assert _evidence(db_path) == frozen

    scored = []

    def score_once(*args, **kwargs):
        assert not scored
        scored.append(True)
        return scorer(*args, **kwargs)

    monkeypatch.setattr(evaluation, "evaluate", score_once)
    report = call("evaluate", at=SETTLE_AT)
    assert len(scored) == 1
    assert report["cohort_sha256"] == seal_sha
    assert report["hda"]["overall"]["n"] == 500
    assert set(report["hda"]["keys"]) == set(keys[:500])
    assert report["htft"]["n"] == 500
    assert report["coverage"]["overall"]["n"] == 501
    assert report["mode"] == "synthetic"
    assert report["formal_readiness"]["sample_minimum_met"] is True
    assert report["formal_readiness"]["qualifies"] is False
    assert call("evaluate", at=later.isoformat()) == report

    # A fresh interpreter has no in-memory cache and must not run the scorer.
    cached = subprocess.run(
        [sys.executable, "-B", "-c",
         "import sys\n"
         "from app.application import rc050_evaluation\n"
         "from scripts import v050_rc\n"
         "def fail(*args, **kwargs): raise AssertionError('cached report was rescored')\n"
         "rc050_evaluation.evaluate = fail\n"
         "sys.exit(v050_rc.main(sys.argv[1:]))",
         "evaluate", "--db", str(db_path), "--synthetic-at", later.isoformat()],
        cwd=Path(runner.__file__).resolve().parents[1], capture_output=True, text=True, check=True,
    )
    assert json.loads(cached.stdout) == report


@pytest.mark.parametrize("config", [
    "configs/protocols/v050-rc.v2.json",
    "configs/models/production_baseline.v1.json",
])
def test_config_byte_change_rejects_existing_ledger(tmp_path, cli, monkeypatch, config):
    db_path, call = cli
    call("init", "--mode", "synthetic", at=LOCK)
    assert call("verify-run", at=LOCK)["forecasts_verified"] == 0
    original_db = db_path.read_bytes()

    # Preserve the logical config path and parsed JSON, changing only fingerprinted
    # bytes. Redirect the read to a temporary file without modifying shared config.
    config_path = Path(runner.__file__).resolve().parents[1] / config
    changed = tmp_path / config_path.name
    changed.write_bytes(config_path.read_bytes() + b"\n")
    open_path = Path.open

    def open_config(path, *args, **kwargs):
        return open_path(changed if path == config_path else path, *args, **kwargs)

    with monkeypatch.context() as edit:
        edit.setattr(Path, "open", open_config)
        assert call("init", "--mode", "synthetic", at=LOCK, code=2)["status"] == "REJECTED"
        assert call("verify-run", at=LOCK, code=2)["reason"] == "PROTOCOL_CONFIG_HASH_CHANGED"
        new_db = tmp_path / "rc050-after-config-change.sqlite3"
        call("init", "--mode", "synthetic", at=LOCK, db=new_db)
        assert call("verify-run", at=LOCK, db=new_db)["forecasts_verified"] == 0

    assert db_path.read_bytes() == original_db
    assert call("verify-run", at=LOCK)["forecasts_verified"] == 0


def test_synthetic_clock_override_is_blocked_on_formal_ledger(tmp_path, cli, monkeypatch):
    _, call = cli
    sources = tmp_path / "sources.json"
    sources.write_text(json.dumps([
        {"country": "TEST", "league_id": f"L{i}", "source_name": "jleague_data_site"} for i in range(8)
    ]), encoding="utf-8")
    monkeypatch.setattr(runner, "verify_research", lambda root: {"test_archive": True})
    call("init", "--mode", "formal", "--sources", sources, "--research-root", tmp_path)
    for command in ("status", "evaluate"):
        response = call(command, at="2099-01-01T00:00:00+08:00", code=2)
        assert response["reason"] == "NO_CLOCK_OVERRIDE_ON_FORMAL_LEDGER"
