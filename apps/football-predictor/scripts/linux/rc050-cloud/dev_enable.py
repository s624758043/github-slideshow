"""Arm the six RC tasks in this development container.

This does not enable formal collection, does not approve a source, and does
not mark the cloud gate ready. The directory it creates disappears with the
container.
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

APP = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(APP), str(APP / "backend")]

from app.application import rc050_cloud_host as host
from app.application import rc050_phase2 as phase2
from app.application import rc050_phase2_storage as storage
from scripts.v050_rc_phase2_smoke import setup


def _now():
    return datetime.now(timezone.utc).isoformat()


def _paths(root):
    root = Path(root).resolve()
    if str(root).startswith("/srv") or root == Path("/"):
        raise RuntimeError("REFUSING_PRODUCTION_PATH_FOR_DEV_ENABLE")
    return root, root / "run", root / "landing", root / "independent-trust"


def _session(root):
    root, run, landing, trust = _paths(root)
    protocol = run / "manifests" / "protocol.json"
    if protocol.is_file():
        lock = storage.load_json(protocol)
        qualified = {tuple(row["source"]): row["mapping"]
                     for row in storage.source_enrollments(run, storage.obj_sha(lock)).values()}
        return root, run, landing, trust, qualified, lock
    root.mkdir(parents=True, exist_ok=True)
    run, landing, trust, qualified, lock = setup(root, leagues=("L1",))
    return root, run, landing, trust, qualified, lock


def _one(run, landing, trust, qualified, lock, task):
    now = datetime.now(timezone.utc)
    try:
        if task == "sync":
            outcome = phase2.sync(run, landing, trust, qualified=qualified, lock=lock, now=now)
        elif task == "fixtures":
            outcome = phase2.fixtures(run)
        elif task == "predict":
            outcome = phase2.predict(run, lock, lambda: now, qualified)
        elif task == "results":
            outcome = phase2.results(run, lock, lambda: now, qualified)
        elif task == "evaluate":
            outcome = phase2.evaluate(run, lock, qualified)
            outcome = {"lines": {name: line["status"] for name, line in outcome["lines"].items()},
                       "formal_sample_count": outcome["formal_sample_count"]}
        elif task == "quality":
            outcome = phase2.quality(run, now, lock["policy"])
        else:
            raise ValueError("UNKNOWN_DEV_TASK")
        return {"task": task, "status": "IDLE" if not outcome else "RAN", "outcome": outcome}
    except ValueError as exc:
        return {"task": task, "status": "IDLE", "reason": str(exc)}


def enable(root):
    facts = host.live_facts()
    kind = host.classify(facts)
    root, run, landing, trust, qualified, lock = _session(root)
    tasks = [_one(run, landing, trust, qualified, lock, task) for task in host.ROLES]
    marker = {
        "schema": "rc050-dev-environment-v1",
        "enabled_at": _now(),
        "environment_class": kind["environment_class"],
        "formal_production": False,
        "formal_collection": False,
        "gate": "BLOCKED",
        "htft_private_storage": "disabled",
        "mode": "synthetic",
        "root": str(root),
        "tasks": tasks,
    }
    (root / "DEV_ENVIRONMENT.json").write_text(json.dumps(marker, ensure_ascii=False, indent=2) + "\n")
    return marker


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("enable", "status", "run"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--task", choices=host.ROLES)
    parser.add_argument("--production", action="store_true")
    args = parser.parse_args(argv)
    if args.production:
        print(json.dumps({"status": "REJECTED", "reason": "DEV_ENABLE_CANNOT_AUTHORIZE_PRODUCTION"}))
        return 2
    if args.command == "enable":
        result = enable(args.root)
    elif args.command == "status":
        result = json.loads((args.root / "DEV_ENVIRONMENT.json").read_text())
    else:
        if not args.task:
            parser.error("run requires --task")
        _, run, landing, trust, qualified, lock = _session(args.root)
        result = _one(run, landing, trust, qualified, lock, args.task)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
