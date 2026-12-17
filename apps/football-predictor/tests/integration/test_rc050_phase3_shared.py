"""Phase 3: ordinary artifacts cannot carry or read private HTFT nine-cell probabilities."""

import json
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from app.application import rc050_htft_access as access
from app.application import rc050_htft_private as private
from app.application import rc050_phase2 as phase2
from app.application import rc050_phase2_storage as storage
from app.application.rc050_inputs import digest
from scripts.v050_rc_phase2_smoke import LOCK_AT, fixture, result, setup, stage

MARKERS = (b"single_alpha", b"dual_alpha", b"independent_convolution", b'"HH"', b'"nine_grid"')


def _bytes(root):
    return b"\n".join(path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file())


def _assert_ordinary_tree(root):
    raw = _bytes(root)
    for marker in MARKERS:
        assert marker not in raw, marker


def _prepare(tmp_path):
    run, landing, trust, qualified, lock = setup(tmp_path, leagues=("L1",))
    issue = LOCK_AT + timedelta(days=1)
    target = fixture("L1", "target", issue + timedelta(hours=2))
    history = [result(fixture("L1", str(i), issue - timedelta(days=i + 1)), (2, 1), (1, 0)) for i in range(31)]
    stage(landing, trust, "fixtures", issue - timedelta(minutes=5), fixtures=[target], history=history)
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=issue)
    phase2.fixtures(run)
    assert phase2.predict(run, lock, lambda: issue, qualified)["counts"]["frozen"] == 1
    private_root = tmp_path / "htft-private"
    private.provision(private_root, protocol_sha=storage.obj_sha(lock), grant_sha=digest(b"phase3-grant"))
    predict_access = access.synthetic_access(
        private_root, shared_root=run, protocol_sha=storage.obj_sha(lock), role="predict", approved=True)
    assert private.predict(predict_access, lock, lambda: issue, qualified)["counts"]["frozen"] == 1
    return run, landing, trust, qualified, lock, private_root, target, issue


def _forecast_digest(root):
    files = list((root / "forecasts/objects").glob("*.json"))
    assert len(files) == 1
    return digest(files[0].read_bytes()), files[0]


def test_htft_absent_from_shared_prediction_blob(tmp_path):
    run, *_ = _prepare(tmp_path)
    blobs = list((run / "predictions/objects").glob("*.json"))
    assert len(blobs) == 1
    body = storage.load_json(blobs[0])
    assert set(body["features"]) == phase2.ORDINARY_FEATURES
    assert "htft" not in body["features"]
    assert set(body["features"]["dc"]) == {"H", "D", "A"}
    assert set(body["features"]["elo"])
    assert body["features"]["score"] != body["features"]["poisson"]
    assert body["features"]["dc"] != next(iter(body["features"]["elo"].values()))
    _assert_ordinary_tree(run / "predictions")
    _assert_ordinary_tree(run / "ledger/snapshots")


def test_htft_absent_from_shared_index(tmp_path):
    run, _, _, _, lock, *_ = _prepare(tmp_path)
    indexes = list((run / "predictions/index").glob("*.json"))
    assert len(indexes) == 1
    assert set(storage.load_json(indexes[0])) == {"key", "forecast_sha256"}
    original = indexes[0].read_bytes()
    indexes[0].write_text(json.dumps({"key": "x", "forecast_sha256": "y", "HH": 0.1}))
    with pytest.raises(ValueError, match="ORDINARY_INDEX_SCHEMA_MISMATCH"):
        phase2._load_forecast(run, indexes[0])
    indexes[0].write_bytes(original)
    _assert_ordinary_tree(run / "predictions/index")
    row = phase2.public_forecast(run, lock, storage.load_json(indexes[0])["key"])
    assert "htft" not in row["features"]


def test_htft_absent_from_shared_ledger(tmp_path):
    run, landing, trust, qualified, lock, _, target, issue = _prepare(tmp_path)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "missing-ht", post, results=[result(target, (2, 1), (None, None))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    phase2.results(run, lock, lambda: post, qualified)
    phase2.evaluate(run, lock, qualified)
    _assert_ordinary_tree(run / "ledger")
    _assert_ordinary_tree(run / "settlements")
    with storage.state(run, readonly=True) as db:
        stored = "\n".join(body for (body,) in db.execute("SELECT body FROM batches"))
    for marker in MARKERS:
        assert marker.decode() not in stored


def test_htft_absent_from_generic_api(tmp_path):
    run, _, _, _, lock, private_root, *_ = _prepare(tmp_path)
    key = storage.load_json(next((run / "predictions/index").glob("*.json")))["key"]
    exported = json.dumps(phase2.public_forecast(run, lock, key))
    for marker in MARKERS:
        assert marker.decode() not in exported
    with pytest.raises(FileNotFoundError):
        phase2.public_forecast(private_root, lock, key)


def test_htft_absent_from_shared_settlements(tmp_path):
    run, landing, trust, qualified, lock, private_root, target, issue = _prepare(tmp_path)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "settlement", post, results=[result(target, (2, 1), (1, 0))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    phase2.results(run, lock, lambda: post, qualified)
    _assert_ordinary_tree(run / "settlements")
    with storage.state(run, readonly=True) as db:
        stored = "\n".join(body for (body,) in db.execute("SELECT body FROM batches"))
    for marker in MARKERS:
        assert marker.decode() not in stored
    assert (private_root / "forecasts/index").is_dir()
    assert not private_root.is_relative_to(run)


def test_htft_absent_from_ordinary_seals(tmp_path, monkeypatch):
    small = phase2.load_policy()
    for line in small["lines"]:
        small["lines"][line] = {"matches": 1, "leagues": 1, "months": 1}
    monkeypatch.setattr(phase2, "load_policy", lambda: small)
    run, landing, trust, qualified, lock, private_root, target, issue = _prepare(tmp_path)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "seal", post, results=[result(target, (2, 1), (1, 0))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    counts = phase2.results(run, lock, lambda: post, qualified)["counts"]
    assert counts.get("sealed_hda") == counts.get("sealed_score") == counts.get("sealed_totals") == 1
    assert "sealed_htft" not in counts
    seals = sorted(path.stem for path in (run / "manifests/line_seals").glob("*.json"))
    assert seals == ["hda", "score", "totals"]
    _assert_ordinary_tree(run / "manifests/line_seals")
    _assert_ordinary_tree(run / "ledger/seals")
    _assert_ordinary_tree(run / "evaluations")
    assert list((private_root / "forecasts/index").glob("*.json"))


def test_htft_absent_from_ordinary_logs(tmp_path):
    run, _, _, qualified, lock, private_root, _, issue = _prepare(tmp_path)
    report = phase2.evaluate(run, lock, qualified)
    storage.audit(run, "predict", issue, "SUCCEEDED", {"counts": {"frozen": 1}})
    storage.audit(run, "evaluate", issue, "SUCCEEDED", {
        "lines": {name: {"status": line["status"], "observed": line["observed"]}
                  for name, line in report["lines"].items()},
        "formal_sample_count": report["formal_sample_count"],
    })
    storage.audit(run, "predict", issue, "FAILED", {"reason": "PHASE2_NO_ACCEPTED_FIXTURE_BATCH", "type": "ValueError"})
    for folder in ("events", "alerts"):
        files = list((run / "ledger" / folder).rglob("*.json"))
        assert files
        for path in files:
            for marker in MARKERS:
                assert marker not in path.read_bytes()
    assert (private_root / "forecasts/index").is_dir()
    assert not any(path.is_relative_to(run) for path in private_root.rglob("*"))


def test_htft_absent_from_generic_exports(tmp_path):
    run, landing, trust, qualified, lock, _, target, issue = _prepare(tmp_path)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "labels", post, results=[result(target, (2, 1), (1, 0))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    phase2.results(run, lock, lambda: post, qualified)
    report = phase2.evaluate(run, lock, qualified)
    assert "htft" not in report["lines"]
    _assert_ordinary_tree(run / "evaluations")
    for path in (run / "ledger").rglob("*.json"):
        for marker in MARKERS:
            assert marker not in path.read_bytes()


def test_htft_private_store_requires_explicit_grant(tmp_path, monkeypatch):
    run, _, _, _, lock, *_ = _prepare(tmp_path)
    denied = tmp_path / "not-granted"
    denied.mkdir()
    denied.chmod(0o700)
    before = sorted(denied.rglob("*"))
    with pytest.raises(PermissionError, match="NOT_APPROVED"):
        access.synthetic_access(denied, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                role="predict", approved=False)
    assert sorted(denied.rglob("*")) == before
    monkeypatch.delenv("FOOTBALL_RC050_ENABLED", raising=False)
    monkeypatch.delenv("FOOTBALL_RC050_HTFT_ENABLED", raising=False)
    with pytest.raises(PermissionError, match="DISABLED"):
        access.authorize(tmp_path / "missing-grant.json", shared_root=run,
                         protocol_sha=storage.obj_sha(lock), role="predict")


def test_htft_private_store_denies_generic_reader(tmp_path):
    run, _, _, qualified, lock, private_root, _, issue = _prepare(tmp_path)
    reader = access.synthetic_access(private_root, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                     role="backup", approved=True)
    with pytest.raises(PermissionError, match="HTFT_ROLE_DENIED"):
        private.predict(reader, lock, lambda: issue, qualified)
    with pytest.raises(PermissionError, match="HTFT_ROLE_DENIED"):
        private.evaluate(reader, lock, lambda: issue, qualified)
    assert "rc050_htft_private" not in Path(phase2.__file__).read_text()


def test_htft_negative_acl(tmp_path):
    run, _, _, _, lock, private_root, *_ = _prepare(tmp_path)
    secret = next((private_root / "forecasts/objects").glob("*.json"))
    secret.chmod(0o600)
    private_root.chmod(0o700)
    script = (
        "import sys\n"
        "try:\n"
        "    open(sys.argv[1], 'rb').read(1)\n"
        "except PermissionError:\n"
        "    sys.exit(0)\n"
        "sys.exit(3)\n"
    )
    attempts = [
        ["sudo", "-n", "-u", "nobody", sys.executable, "-c", script, str(secret)],
        ["setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups", "--inh-caps=-all",
         sys.executable, "-c", script, str(secret)],
    ]
    errors = []
    for command in attempts:
        try:
            outcome = subprocess.run(command, capture_output=True, text=True, timeout=20)
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            errors.append(repr(exc))
            continue
        if outcome.returncode == 0:
            return
        errors.append(f"{command[0]}:{outcome.returncode}:{outcome.stderr.strip()}")
    pytest.fail("OS denial was not demonstrated: " + " | ".join(errors))


def test_htft_freeze_is_immutable(tmp_path):
    _, _, _, qualified, lock, private_root, _, issue = _prepare(tmp_path)
    first, path = _forecast_digest(private_root)
    shared = private_root.parent / "run"
    again = access.synthetic_access(private_root, shared_root=shared, protocol_sha=storage.obj_sha(lock),
                                    role="predict", approved=True)
    assert private.predict(again, lock, lambda: issue, qualified)["counts"]["already_frozen"] == 1
    with pytest.raises(ValueError, match="IMMUTABLE_ARTIFACT_CONFLICT"):
        storage.put_json(path, {"replaced": True})
    assert digest(path.read_bytes()) == first


def test_htft_missing_label_no_publication(tmp_path):
    run, landing, trust, qualified, lock, private_root, target, issue = _prepare(tmp_path)
    before, _ = _forecast_digest(private_root)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "missing-ht", post, results=[result(target, (2, 1), (None, None))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    phase2.results(run, lock, lambda: post, qualified)
    evaluator = access.synthetic_access(private_root, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                        role="evaluate", approved=True)
    report = private.evaluate(evaluator, lock, lambda: post, qualified)
    assert report["published_probabilities"] is False
    assert report["status"] == "COLLECTING"
    assert report["exclusions"].get("TARGET_HT_MISSING", 0) >= 1
    assert "single_alpha" not in json.dumps(report)
    assert _forecast_digest(private_root)[0] == before
    _assert_ordinary_tree(run)


def test_htft_corrected_label_matches_original_prediction(tmp_path):
    run, landing, trust, qualified, lock, private_root, target, issue = _prepare(tmp_path)
    original, _ = _forecast_digest(private_root)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "missing-ht", post, results=[result(target, (2, 1), (None, None))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    phase2.results(run, lock, lambda: post, qualified)
    evaluator = access.synthetic_access(private_root, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                        role="evaluate", approved=True)
    private.evaluate(evaluator, lock, lambda: post, qualified)
    revised = post + timedelta(days=1)
    stage(landing, trust, "corrected-ht", revised, results=[result(target, (2, 1), (1, 0), known_at=revised)])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=revised)
    phase2.results(run, lock, lambda: revised, qualified)
    private.evaluate(evaluator, lock, lambda: revised, qualified)
    db = sqlite3.connect(private_root / "evaluation/matches.sqlite3")
    traces = [json.loads(body) for (body,) in db.execute("SELECT body FROM matches ORDER BY seq")]
    db.close()
    assert len(traces) == 2
    assert traces[0]["forecast_sha256"] == traces[1]["forecast_sha256"]
    assert traces[1]["recomputed"] is False
    assert traces[1]["ht_home"] == 1 and traces[1]["ht_away"] == 0
    assert _forecast_digest(private_root)[0] == original


def test_htft_never_recomputes_after_target_label_arrives(tmp_path, monkeypatch):
    run, landing, trust, qualified, lock, private_root, target, issue = _prepare(tmp_path)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "label", post, results=[result(target, (2, 1), (1, 0))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    phase2.results(run, lock, lambda: post, qualified)

    def forbidden(*args, **kwargs):
        raise AssertionError("target label caused a recomputation")

    monkeypatch.setattr(private.rc050_model, "calculate", forbidden)
    predictor = access.synthetic_access(private_root, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                        role="predict", approved=True)
    assert private.predict(predictor, lock, lambda: issue, qualified)["counts"]["already_frozen"] == 1
    evaluator = access.synthetic_access(private_root, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                        role="evaluate", approved=True)
    report = private.evaluate(evaluator, lock, lambda: post, qualified)
    assert report["published_probabilities"] is False
    assert "single_alpha" not in json.dumps(report)


def test_htft_private_storage_disabled_without_approval(tmp_path, monkeypatch):
    run, _, _, _, lock, *_ = _prepare(tmp_path)
    monkeypatch.setenv("FOOTBALL_RC050_ENABLED", "1")
    monkeypatch.setenv("FOOTBALL_RC050_HTFT_ENABLED", "1")
    monkeypatch.setenv("FOOTBALL_RC050_HTFT_GRANT_SHA256", digest(b"not-a-user-approval"))
    with pytest.raises(PermissionError, match="HTFT_FORMAL_ACL_NOT_VERIFIED"):
        access.authorize(tmp_path / "grant.json", shared_root=run, protocol_sha=storage.obj_sha(lock),
                         role="predict")
    with pytest.raises(PermissionError, match="NOT_APPROVED"):
        access.synthetic_access(tmp_path / "htft-private", shared_root=run,
                                protocol_sha=storage.obj_sha(lock), role="predict", approved=False)


def test_htft_separate_backup_and_restore(tmp_path):
    run, _, _, _, lock, private_root, *_ = _prepare(tmp_path)
    original, _ = _forecast_digest(private_root)
    backup_root = tmp_path / "htft-backup"
    restored = tmp_path / "htft-restored"
    for path in (backup_root, restored):
        path.mkdir()
        path.chmod(0o700)
    holder = access.synthetic_access(private_root, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                     role="backup", approved=True)
    with pytest.raises(PermissionError, match="HTFT_BACKUP_NOT_SEPARATE"):
        private.backup(holder, run / "ledger")
    manifest = private.backup(holder, backup_root)
    assert manifest["files"]
    assert (backup_root / "backup-manifest.json").is_file()
    assert "backup-manifest.json" not in {path.name for path in run.rglob("*")}
    copied = private.restore(holder, backup_root, restored)
    assert copied == {"files": len(manifest["files"]), "recomputed": False}
    restored_access = access.synthetic_access(restored, shared_root=run, protocol_sha=storage.obj_sha(lock),
                                              role="backup", approved=True)
    assert private._forecasts(restored_access)
    assert _forecast_digest(restored)[0] == original
    _assert_ordinary_tree(run)


def test_htft_cross_line_seal_regression_and_legacy_ledger_refusal(tmp_path):
    run, landing, trust, qualified, lock, _, target, issue = _prepare(tmp_path)
    post = issue + timedelta(hours=6)
    stage(landing, trust, "ordinary-label", post, results=[result(target, (2, 1), (1, 0))])
    phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=post)
    counts = phase2.results(run, lock, lambda: post, qualified)["counts"]
    assert "sealed_htft" not in counts
    report = phase2.evaluate(run, lock, qualified)
    assert set(report["lines"]) == set(phase2.ORDINARY_LINES)
    with storage.state(run) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO line_seals VALUES ('htft', '{}')")
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "ledger").mkdir()
    old = sqlite3.connect(legacy / "ledger/phase2.sqlite3")
    old.execute(f"PRAGMA application_id={0x52433230}")  # former RC20 ledger, not migrated
    old.commit()
    old.close()
    with pytest.raises(ValueError, match="NOT_PHASE3_STATE_NO_MIGRATION"):
        with storage.state(legacy, readonly=True):
            pass
