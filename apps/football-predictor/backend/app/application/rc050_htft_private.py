"""Private HTFT lane. It never writes the ordinary prediction root or ledger."""

import json
import sqlite3
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from app.application import rc050_config, rc050_model
from app.application import rc050_phase2 as ordinary
from app.application import rc050_phase2_metrics as metrics
from app.application.rc050_htft_access import _mode_0700
from app.application.rc050_inputs import (
    IDENTITY, MATCH_CONTEXT, canonical, clock, digest, freeze_history, information_time, iso, version_time,
)
from app.application.rc050_phase2_storage import load_json, obj_sha, put_json, state

MODELS = ("single_alpha", "dual_alpha", "independent_convolution")
PRIVATE_DB = 0x48544654


def provision(root, *, protocol_sha, grant_sha, mode="synthetic"):
    """Create an owner-only private root. This is not a formal approval."""
    root = Path(root).resolve()
    if root.exists():
        raise ValueError("HTFT_PRIVATE_ROOT_MUST_BE_NEW")
    root.mkdir()
    root.chmod(0o700)
    marker = {"schema": "rc050-private-htft-v1", "mode": mode, "protocol_sha256": protocol_sha,
              "grant_sha256": grant_sha, "immutable": True}
    put_json(root / "marker.json", marker)
    return marker


def _audit(access, event):
    access.require("predict", "evaluate", "backup")
    row = {**event, "role": access.role, "grant_sha256": access.grant_sha}
    put_json(access.path("audit", access.role, f"{obj_sha(row)}.json"), row)


def _forecasts(access):
    access.require("predict", "evaluate", "backup")
    found = {}
    for path in sorted(access.path("forecasts", "index").glob("*.json")):
        index = load_json(path)
        body = load_json(access.path("forecasts", "objects", f"{index['forecast_sha256']}.json"))
        if obj_sha(body) != index["forecast_sha256"] or body["immutable"] is not True:
            raise ValueError("HTFT_PRIVATE_FORECAST_HASH_CHANGED")
        if body["protocol_sha256"] != access.protocol_sha:
            raise ValueError("HTFT_PROTOCOL_MISMATCH")
        found[body["key"]] = body
    return found


def predict(access, lock, now, qualified):
    access.require("predict")
    if access.mode != lock["mode"] or access.protocol_sha != obj_sha(lock):
        raise ValueError("HTFT_PROTOCOL_MISMATCH")
    if lock["policy"]["htft"] != "private_prekick_forecast_with_30_history_then_valid_target_label_required":
        raise PermissionError("HTFT_PRIVATE_STORAGE_DISABLED")
    _, arms, _ = rc050_config.load_config()
    scope = ordinary._scope(access.shared_root, lock, qualified)
    cutoff = now()
    history = ordinary._accepted(access.shared_root, "history")
    counts = defaultdict(int)
    for key, fixture in ordinary._latest_fixtures(ordinary._accepted(access.shared_root, "fixtures"), cutoff):
        if key in _forecasts(access):
            counts["already_frozen"] += 1
            continue
        if fixture is None:
            counts["fixture_ambiguous"] += 1
            continue
        kickoff = clock(fixture["kickoff_at"])
        enrolled = scope.get(ordinary._source_key(fixture))
        if (enrolled is None or cutoff < clock(enrolled["effective_at"]) or kickoff <= clock(enrolled["effective_at"])
                or kickoff < clock(lock["starts_at"]) or not cutoff <= kickoff
                or kickoff - cutoff > timedelta(hours=lock["policy"]["issue_horizon_hours"])):
            counts["not_eligible"] += 1
            continue
        admitted, _ = freeze_history(fixture, history, cutoff)
        issued = now()
        if not cutoff <= issued < kickoff:
            counts["not_eligible"] += 1
            continue
        calculated = rc050_model.calculate(fixture, admitted, configs=arms)
        snap = {"fixture": fixture, "history": admitted, "cutoff": iso(cutoff)}
        record = {
            "schema": "rc050-private-htft-forecast-v1", "key": key, "fixture": fixture,
            "generated_at": iso(issued), "kickoff_at": fixture["kickoff_at"], "cutoff": iso(cutoff),
            "frozen_at": iso(issued), "model_version": "rc050-htft-private-v1",
            "config_sha256": obj_sha({name: cfg.__dict__ for name, cfg in arms}),
            "input_snapshot_sha256": obj_sha(snap), "immutable": True,
            "grant_sha256": access.grant_sha, "protocol_sha256": access.protocol_sha,
            "history_ht_count": calculated["coverage"]["historical_ht_raw_count"],
            "nine_grid": calculated["htft"], "reason": calculated["coverage"]["coverage_failure_reason"],
        }
        forecast_sha = obj_sha(record)
        put_json(access.path("snapshots", f"{record['input_snapshot_sha256']}.json"), snap)
        put_json(access.path("forecasts", "objects", f"{forecast_sha}.json"), record)
        put_json(access.path("forecasts", "index", f"{obj_sha(key)}.json"),
                 {"key": key, "forecast_sha256": forecast_sha})
        _audit(access, {"action": "freeze", "key": key, "forecast_sha256": forecast_sha,
                        "published": bool(record["nine_grid"])})
        counts["frozen" if record["nine_grid"] else "withheld"] += 1
    return {"counts": dict(counts)}


def _private_state(access):
    access.require("evaluate")
    path = access.path("evaluation", "matches.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA application_id={PRIVATE_DB}")
    db.execute("CREATE TABLE IF NOT EXISTS matches "
               "(seq INTEGER PRIMARY KEY, match_key TEXT NOT NULL, body TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS seal (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)")
    return db


def evaluate(access, lock, now, qualified):
    access.require("evaluate")
    if access.protocol_sha != obj_sha(lock):
        raise ValueError("HTFT_PROTOCOL_MISMATCH")
    forecasts = _forecasts(access)
    with state(access.shared_root, readonly=True) as shared:
        groups = defaultdict(list)
        for (body,) in shared.execute("SELECT body FROM batches ORDER BY seq"):
            for row in json.loads(body)["actuals"]:
                groups[row["key"]].append(row)
    actuals = {}
    for key, versions in groups.items():
        latest = max(versions, key=version_time)
        same = [row for row in versions if version_time(row) == version_time(latest)]
        chosen = min(same, key=canonical)
        if all(row["ht_home"] == chosen["ht_home"] and row["ht_away"] == chosen["ht_away"] for row in same):
            actuals[key] = chosen
    db = _private_state(access)
    try:
        for key, forecast in forecasts.items():
            actual = actuals.get(key)
            if actual is None or any(actual[k] != forecast["fixture"][k] for k in (*IDENTITY, *MATCH_CONTEXT)):
                continue
            if information_time(actual) > now():
                continue
            trace = {"forecast_sha256": obj_sha(forecast), "ht_home": actual.get("ht_home"),
                     "ht_away": actual.get("ht_away"), "ht_failure_reason": actual.get("ht_failure_reason"),
                     "matched_at": iso(now()), "recomputed": False}
            body = canonical(trace)
            known = {row for (row,) in db.execute("SELECT body FROM matches WHERE match_key=?", (key,))}
            if body not in known:
                db.execute("INSERT INTO matches(match_key,body) VALUES(?,?)", (key, body))
        db.commit()
        linked = {key: forecast for key, forecast in forecasts.items()
                  if forecast["nine_grid"] and key in actuals}
        joined = {key: actuals[key] for key in linked}
        adapted = {key: {"key": key, "fixture": row["fixture"], "features": {"htft": row["nine_grid"]}}
                   for key, row in linked.items()}
        keys, observed, excluded = metrics.members("htft", adapted, joined, qualified)
        gate = lock["policy"]["lines"]["htft"]
        sealed = db.execute("SELECT body FROM seal").fetchone()
        if sealed is None and keys and all(observed[k] >= gate[k] for k in gate):
            report = metrics.score_line("htft", adapted, joined, keys)
            db.execute("INSERT INTO seal VALUES (1,?)", (canonical({
                "keys": keys, "observed": observed, "metrics": report, "recomputed": False,
            }),))
            db.commit()
            sealed = db.execute("SELECT body FROM seal").fetchone()
        status = "SEALED" if sealed else "COLLECTING"
        return {"line": "htft", "status": status, "observed": observed, "exclusions": excluded,
                "published_probabilities": False}
    finally:
        db.close()


def _separate(path, other):
    path, other = Path(path).resolve(), Path(other).resolve()
    return path != other and not path.is_relative_to(other) and not other.is_relative_to(path)


def _contained(root, relative):
    target = root.joinpath(*Path(relative).parts)
    if target.resolve() != target or not target.is_relative_to(root):
        raise ValueError("HTFT_BACKUP_PATH_ESCAPE")
    return target


def backup(access, dest):
    """Copy the private root to a separate owner-only directory. Shared storage is refused."""
    access.require("backup")
    dest = Path(dest).resolve()
    if not _separate(dest, access.root) or not _separate(dest, access.shared_root):
        raise PermissionError("HTFT_BACKUP_NOT_SEPARATE")
    _mode_0700(dest)
    listed = []
    for path in sorted(p for p in access.root.rglob("*") if p.is_file() and p.name != "backup-manifest.json"):
        rel = path.relative_to(access.root).as_posix()
        raw = path.read_bytes()
        target = _contained(dest, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() != raw:
            raise ValueError("HTFT_BACKUP_CONFLICT")
        if not target.exists():
            target.write_bytes(raw)
            target.chmod(0o600)
        listed.append({"path": rel, "sha256": digest(raw)})
    manifest = {"files": listed, "grant_sha256": access.grant_sha, "protocol_sha256": access.protocol_sha}
    put_json(dest / "backup-manifest.json", manifest)
    return manifest


def restore(access, backup_root, dest):
    """Restore only into a new private root. A shared or ordinary root is refused."""
    access.require("backup")
    dest = Path(dest).resolve()
    if not _separate(dest, access.shared_root) or dest == access.shared_root:
        raise PermissionError("HTFT_RESTORE_REFUSES_SHARED_ROOT")
    manifest = load_json(Path(backup_root).resolve() / "backup-manifest.json")
    if manifest["protocol_sha256"] != access.protocol_sha or manifest["grant_sha256"] != access.grant_sha:
        raise ValueError("HTFT_BACKUP_IDENTITY_MISMATCH")
    if any(dest.iterdir()):
        raise ValueError("HTFT_RESTORE_DESTINATION_NOT_EMPTY")
    dest.chmod(0o700)
    for item in manifest["files"]:
        raw = _contained(Path(backup_root).resolve(), item["path"]).read_bytes()
        if digest(raw) != item["sha256"]:
            raise ValueError("HTFT_RESTORE_MISMATCH")
        target = _contained(dest, item["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        target.chmod(0o600)
    return {"files": len(manifest["files"]), "recomputed": False}
