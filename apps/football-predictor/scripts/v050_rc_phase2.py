"""Phase 2 local dispatcher; preview and provision only by explicit operator action."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.application import rc050_phase2 as phase2
from app.application import rc050_phase2_storage as storage


def utc_now():
    return datetime.now(timezone.utc)


@contextmanager
def task_lock(root, task):
    """Crash-releasing per-task lock independent of the settlement transaction DB."""
    path = storage.checked_child(root, "ledger", f"task-{task}.sqlite3")
    db = sqlite3.connect(path, timeout=1)
    try:
        db.execute("BEGIN IMMEDIATE")
        yield
    finally:
        db.close()


def dispatch(root, landing, trust, lock, qualified, task, *, now=utc_now):
    if task == "sync":
        outcome = phase2.sync(root, landing, trust, qualified=qualified, lock=lock, now=now())
        if not outcome["receipts"]:
            raise ValueError("PHASE2_NO_APPROVED_SOURCE_RECEIPTS")
        return outcome
    if task == "fixtures":
        outcome = phase2.fixtures(root)
        if not outcome["receipts"]:
            raise ValueError("PHASE2_NO_VERIFIED_FIXTURE_OR_HISTORY_BATCH")
        return outcome
    if task == "predict":
        if not any(storage.checked_child(root, "fixtures", "accepted", "fixtures").glob("*.json")):
            raise ValueError("PHASE2_NO_ACCEPTED_FIXTURE_BATCH")
        return phase2.predict(root, lock, now, qualified)
    if task == "results":
        outcome = phase2.results(root, lock, now, qualified)
        if not outcome["receipts"]:
            raise ValueError("PHASE2_NO_VERIFIED_RESULTS_BATCH")
        return outcome
    if task == "evaluate":
        outcome = phase2.evaluate(root, lock, qualified)
        # Windows task stdout/audit gets coverage only. Metrics live in the
        # per-line immutable report, with the site's evaluation-role ACL.
        return {"lines": {name: {k: line[k] for k in ("status", "observed")} for name, line in
                          outcome["lines"].items()}, "formal_sample_count": outcome["formal_sample_count"]}
    if task == "quality":
        quality_at = now()
        health = phase2.quality(root, quality_at, lock["policy"])
        sources = phase2.audit_captures(root)
        details = {"tasks": health, "verified_captures": sources}
        key = storage.obj_sha(details)
        storage.put_json(storage.checked_child(root, "ledger", "quality", f"{key}.json"), details)
        unhealthy = [name for name, item in health.items() if name != "quality"
                     and (item["stale"] or item["last_status"] != "SUCCEEDED")]
        missing = sorted({key[2] for key in qualified} - set(sources))
        if missing:
            unhealthy.extend(f"no_verified_capture:{source}" for source in missing)
        if unhealthy:
            raise ValueError(f"PHASE2_TASK_ALERT: {','.join(unhealthy)}")
        return {"last_success": {name: item["last_success"] for name, item in health.items()}}
    raise ValueError("PHASE2_UNKNOWN_TASK")


def run_task(registration, task):
    if os.environ.get("FOOTBALL_RC050_ENABLED") != "1":
        return {"status": "DISABLED", "task": task}
    root, landing, trust, qualified, approval, runtime = storage.authorize(registration, task, utc_now())
    try:
        with task_lock(root, task):
            lock = phase2.anchor(root, mode="formal", authorization=approval, now=utc_now(),
                                 runtime={**runtime, "storage": [str(root), str(landing), str(trust)]},
                                 qualified=qualified)
            outcome = dispatch(root, landing, trust, lock, qualified, task)
            storage.audit(root, task, utc_now(), "SUCCEEDED", {**outcome, "authorization_sha256": approval})
    except Exception as exc:
        storage.audit(root, task, utc_now(), "FAILED",
                      {"reason": str(exc), "type": type(exc).__name__, "authorization_sha256": approval})
        raise
    return {"status": "SUCCEEDED", "task": task, **outcome}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    run = subs.add_parser("run-task")
    run.add_argument("--registration", type=Path, required=True)
    run.add_argument("--task", choices=storage.TASKS, required=True)
    capture = subs.add_parser("windows-capture-preflight", help="read-only check; never invokes the collector")
    capture.add_argument("--registration", type=Path, required=True)
    provision = subs.add_parser("prepare-storage")
    provision.add_argument("--root", type=Path, required=True)
    provision.add_argument("--storage-id", required=True)
    subs.add_parser("fingerprint")
    args = parser.parse_args(argv)
    try:
        if args.command == "run-task":
            result = run_task(args.registration, args.task)
        elif args.command == "windows-capture-preflight":
            if os.environ.get("FOOTBALL_RC050_ENABLED") != "1":
                result = {"status": "DISABLED"}
            else:
                storage.authorize(args.registration, "sync", utc_now(), windows_capture=True)
                result = {"status": "READY", "source_id": "zqszsc-page", "mode": "DIAGNOSTIC_ONLY"}
        elif args.command == "prepare-storage":
            result = storage.init_storage(args.root, mode="formal", storage_id=args.storage_id)
        else:
            runtime = storage.runtime_manifest()
            result = {"runtime": runtime, "runtime_sha256": storage.obj_sha(runtime),
                      "source_registry_sha256": (storage.digest(storage.REGISTRY.read_bytes())
                                                 if storage.REGISTRY.exists() else None)}
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "REJECTED", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
