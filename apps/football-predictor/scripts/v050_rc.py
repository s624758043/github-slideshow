"""Default-off, local-only 0.5.0-RC entry point. Run with PYTHONPATH=backend."""

import argparse
import json
import os
import platform
import sqlite3
import sys
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from app.application import rc050_evaluation, rc050_inputs, rc050_ledger, rc050_model
from app.application.rc050_inputs import (
    IDENTITY, MATCH_CONTEXT, OFFICIAL, canonical, clock, digest, freeze_history,
    information_time, iso, read_bundle, version_time,
)

APP = Path(__file__).resolve().parents[1]
RESEARCH = APP / "backend/app/application/rc050_research.sha256"
EXPERIMENT_COMMIT = "fbef58ec644edfc27a5c9195731b8d9f6d26bb8f"
PRODUCTION_COMMIT = "58dc23b89dde970eada230206dd874e23c19b6e5"
FIRST_UNEXPOSED_DAY = datetime(2026, 12, 18, tzinfo=ZoneInfo("Asia/Shanghai"))
# Pre-registered protocol, hashed into each ledger before capture.
RULES = {
    "timezone": "Asia/Shanghai", "window_days": 56, "result_grace_days": 7,
    "issue_horizon_hours": 24, "same_match_min": 500, "league_min": 8, "month_min": 2,
    "logloss_improvement_paired_se_multiple": 2, "goal_interval_hits_may_drop": False,
    "hda_order": ["H", "D", "A"], "bin_widths": [0.10, 0.05],
    "promotion": False, "experiment": "four parallel Elo shadows; no selection on formal labels",
}


def verify_research(root):
    fixed = {}
    for line in RESEARCH.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        if digest((root / name).read_bytes()) != expected:
            raise ValueError(f"RESEARCH_SHA256_MISMATCH: {name}")
        fixed[name] = expected
    walk = json.loads((root / "internal/v050-walk-forward-run.json").read_text())
    cal = json.loads((root / "internal/v050-calibration-diagnosis.json").read_text())
    htft = json.loads((root / "internal/v050-htft-diagnosis.json").read_text())
    acceptance = {"n": 19964, "log_loss": 1.0252908287150573, "interval_hits": 9235,
                  "used_for_selection": False}
    if (walk["independent_final_test_matches"] != 0
            or cal["provenance"]["repository_commit"] != EXPERIMENT_COMMIT
            or not walk["reproduction"]["ok"]
            or {k: walk["reproduction"][k] for k in acceptance} != acceptance
            or htft["archive_0_4_4_reproduction"] != acceptance
            or cal["original_json_audit"]["top_level_metadata"]["reproduction"] != walk["reproduction"]):
        raise ValueError("ARCHIVE_BASELINE_MISMATCH")
    return {"research_hashes": fixed, "experiment_commit": EXPERIMENT_COMMIT,
            "production_commit": PRODUCTION_COMMIT, "archive_acceptance": acceptance,
            "independent_final_test_matches": 0}


def _fingerprint():
    app = APP / "backend/app"
    paths = [Path(m.__file__).resolve() for m in
             (rc050_evaluation, rc050_inputs, rc050_ledger, rc050_model)]
    paths += [Path(__file__).resolve(), RESEARCH, app / "application/predict.py"]
    paths += [app / f"domain/{name}.py" for name in ("htft", "markets", "poisson", "strength")]
    return {
        "sha256": {str(p.relative_to(APP)): digest(p.read_bytes()) for p in paths},
        "python": platform.python_version(), "numpy": np.__version__, "sqlite": sqlite3.sqlite_version,
    }


def _now(args):
    return clock(args.synthetic_at) if args.synthetic_at else datetime.now(timezone.utc)


def _protocol(db, args):
    record = rc050_ledger.get(db, "protocol", 1)
    if not record or record["code"] != _fingerprint() or record["rules"] != RULES:
        raise ValueError("PROTOCOL_OR_CODE_HASH_CHANGED")
    if args.synthetic_at and record["mode"] != "synthetic":
        raise ValueError("NO_CLOCK_OVERRIDE_ON_FORMAL_LEDGER")
    return record


def init(args):
    if args.synthetic_at and args.mode != "synthetic":
        raise ValueError("NO_CLOCK_OVERRIDE_ON_FORMAL_LEDGER")
    now = _now(args)
    beijing = ZoneInfo(RULES["timezone"])
    starts = datetime.combine(now.astimezone(beijing).date() + timedelta(days=1), time(), beijing)
    if args.mode == "formal":
        starts = max(starts, FIRST_UNEXPOSED_DAY)
        entries = json.loads(args.sources.read_bytes()) if args.sources else []
        aliases = {(x["country"], x["league_id"]): x["source_name"] for x in entries}
        if (len(aliases) != len(entries) or len(aliases) < RULES["league_min"]
                or any(not c or not l or c != c.strip() or l != l.strip()
                       or v not in OFFICIAL for (c, l), v in aliases.items())):
            raise ValueError("FORMAL_REQUIRES_AT_LEAST_EIGHT_EXACT_LOCKED_OFFICIAL_LEAGUES")
        # Freeze the verified references before a formal cohort can begin.
        if not args.research_root:
            raise ValueError("FORMAL_REQUIRES_RESEARCH_SEAL")
    else:
        entries = []
    archive = verify_research(args.research_root) if args.research_root else None
    ends = starts + timedelta(days=RULES["window_days"])
    release = ends + timedelta(days=RULES["result_grace_days"])
    record = {
        "mode": args.mode, "rules": RULES, "code": _fingerprint(), "locked_at": iso(now),
        "starts_at": iso(starts), "ends_at": iso(ends), "release_at": iso(release),
        "sources": sorted(entries, key=canonical), "archive": archive,
        "elo": {key: asdict(cfg) for key, cfg in rc050_model.CONFIGS},
    }
    rc050_ledger.initialize(args.db, record)
    return record


def _import(db, protocol, manifest, kind, now, channel):
    if manifest is None:
        return [], None, []
    sources = {(x["country"], x["league_id"]): x["source_name"] for x in protocol["sources"]}
    try:
        rows, errors, sha = read_bundle(manifest, mode=protocol["mode"], kind=kind, now=now, sources=sources)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        with db:
            rc050_ledger.put(db, "audits", {"channel": channel, "status": "BUNDLE_REJECTED",
                                           "manifest": manifest.name, "reason": str(exc)})
        raise
    with db:
        rc050_ledger.put(db, "audits", {"channel": channel, "bundle_sha256": sha,
                                       "admitted": len(rows), "rejections": errors})
    return rows, sha, errors


def _fixtures(rows):
    groups = {}
    for row in rows:
        groups.setdefault(row["key"], []).append(row)
    for key in sorted(groups):
        versions = groups[key]
        latest_time = max(row["collected_at"] for row in versions)
        latest = [row for row in versions if row["collected_at"] == latest_time]
        match = min(latest, key=canonical)
        conflict = any(any(r[col] != match[col] for col in MATCH_CONTEXT) for r in latest)
        yield key, None if conflict else match


def collect(args):
    if os.environ.get("FOOTBALL_RC050_ENABLED") != "1":
        return {"status": "DISABLED", "forecasts_created": 0}
    cutoff = _now(args)
    with rc050_ledger.ledger(args.db, write=True) as db:
        protocol = _protocol(db, args)
        if cutoff < clock(protocol["locked_at"]):
            raise ValueError("CUTOFF_BEFORE_PROTOCOL_LOCK")
        fixtures, fixture_sha, fixture_rejected = _import(
            db, protocol, args.fixtures, "fixtures", cutoff, "fixture"
        )
        history, history_sha, history_rejected = _import(
            db, protocol, args.history, "results", cutoff, "history"
        )
        results = []
        for key, fixture in _fixtures(fixtures):
            previous = rc050_ledger.get(db, "predictions", key)
            if previous:
                status = ("FIXTURE_CHANGED_AFTER_FREEZE" if fixture and any(
                    previous["fixture"][k] != fixture[k] for k in MATCH_CONTEXT
                ) else "ALREADY_FROZEN")
            elif fixture is None:
                status = "AMBIGUOUS_FIXTURE"
            else:
                kickoff = clock(fixture["kickoff_at"])
                if not clock(protocol["starts_at"]) <= kickoff < clock(protocol["ends_at"]):
                    status = "OUTSIDE_LOCKED_COHORT"
                elif cutoff >= kickoff:
                    status = "MISSED_PREMATCH_NO_BACKFILL"
                elif kickoff - cutoff > timedelta(hours=RULES["issue_horizon_hours"]):
                    status = "NOT_IN_ISSUE_HORIZON"
                else:
                    admitted, ambiguous = freeze_history(fixture, history, cutoff)
                    snapshot = {"fixture": fixture, "cutoff": iso(cutoff),
                                "history_bundle_sha256": history_sha, "history": admitted,
                                "ambiguous_history_ids": ambiguous}
                    features = rc050_model.calculate(fixture, admitted)
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        issued = _now(args)
                        if not cutoff <= issued < kickoff:
                            status = "MISSED_PREMATCH_NO_BACKFILL"
                        elif rc050_ledger.get(db, "predictions", key):
                            status = "ALREADY_FROZEN"
                        else:
                            snapshot_id, _ = rc050_ledger.put(db, "snapshots", snapshot)
                            prediction = {
                                "key": key, "fixture": fixture, "mode": protocol["mode"],
                                "cutoff": iso(cutoff), "issued_at": iso(issued), "snapshot_sha256": snapshot_id,
                                "protocol_sha256": digest(canonical(protocol).encode()), **features,
                            }
                            rc050_ledger.put(db, "predictions", prediction, key=key)
                            status = "FROZEN" if features["elo"] else features["prediction_failure_reason"]
            results.append({"key": key, "status": status})
        with db:
            rc050_ledger.put(db, "audits", {"channel": "collect", "fixture_bundle_sha256": fixture_sha,
                                           "history_bundle_sha256": history_sha, "results": results})
    return {"fixtures": len(fixtures), "history": len(history), "fixture_rejected": fixture_rejected,
            "history_rejected": history_rejected, "results": results}


def settle(args):
    now = _now(args)
    with rc050_ledger.ledger(args.db, write=True) as db:
        protocol = _protocol(db, args)
        if not clock(protocol["locked_at"]) <= now < clock(protocol["release_at"]):
            raise ValueError("SETTLEMENT_LEDGER_NOT_OPEN")
        actuals, sha, rejected = _import(db, protocol, args.actuals, "results", now, "actual")
        outcomes = []
        with db:
            db.execute("BEGIN IMMEDIATE")
            if _now(args) >= clock(protocol["release_at"]):
                raise ValueError("SETTLEMENT_LEDGER_NOT_OPEN")
            for result in actuals:
                frozen = rc050_ledger.get(db, "predictions", result["key"])
                if frozen is None:
                    status = "NO_FROZEN_FIXTURE"
                elif any(result[k] != frozen["fixture"][k] for k in (*IDENTITY, *MATCH_CONTEXT)):
                    status = "ACTUAL_FIXTURE_IDENTITY_CONFLICT"
                elif information_time(result) > now:
                    status = "ACTUAL_NOT_YET_AVAILABLE"
                else:
                    _, created = rc050_ledger.put(db, "settlements", result)
                    status = "SETTLED" if created else "ALREADY_SETTLED"
                outcomes.append({"key": result["key"], "status": status})
            rc050_ledger.put(db, "audits", {"channel": "settle", "bundle_sha256": sha,
                                           "results": outcomes})
            if _now(args) >= clock(protocol["release_at"]):
                raise ValueError("SETTLEMENT_LEDGER_NOT_OPEN")
    return {"results": outcomes, "rejected": rejected}


def evaluate(args):
    now = _now(args)
    with rc050_ledger.ledger(args.db) as db:
        protocol = _protocol(db, args)
        complete = now >= clock(protocol["release_at"])
        if protocol["mode"] == "formal" and not complete:
            raise ValueError("FORMAL_RESULTS_STILL_SEALED")
        actuals, conflicts = [], []
        groups = defaultdict(list)
        for row in rc050_ledger.objects(db, "settlements"):
            groups[row["key"]].append(row)
        for key, versions in sorted(groups.items()):
            latest = max(map(version_time, versions))
            matching = [r for r in versions if version_time(r) == latest]
            chosen = min(matching, key=canonical)
            if any(any(r[col] != chosen[col] for col in
                       ("ft_home", "ft_away", "ht_home", "ht_away")) for r in matching):
                conflicts.append(key)
            else:
                actuals.append(chosen)
        result = rc050_evaluation.evaluate(rc050_ledger.objects(db, "predictions"), actuals,
                                           formal_window_complete=complete)
        result["settlement_conflicts"] = conflicts
        result["mode"] = protocol["mode"]
        return result


def verify_run(args):
    with rc050_ledger.ledger(args.db) as db:
        protocol = _protocol(db, args)
        count = 0
        for p in rc050_ledger.objects(db, "predictions"):
            snap = rc050_ledger.get(db, "snapshots", p["snapshot_sha256"])
            if (not snap or digest(canonical(snap).encode()) != p["snapshot_sha256"]
                    or digest(canonical(protocol).encode()) != p["protocol_sha256"]
                    or snap["fixture"] != p["fixture"] or snap["cutoff"] != p["cutoff"]
                    or not clock(p["cutoff"]) <= clock(p["issued_at"]) < clock(p["fixture"]["kickoff_at"])):
                raise ValueError("FORECAST_OR_SNAPSHOT_INTEGRITY_FAILURE")
            features = rc050_model.calculate(snap["fixture"], snap["history"])
            if any(p[k] != v for k, v in features.items()):
                raise ValueError("FORECAST_REPRODUCTION_FAILURE")
            count += 1
        return {"forecasts_verified": count, "mode": protocol["mode"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    research = subs.add_parser("verify-research")
    research.add_argument("root", type=Path)
    for command in ("init", "collect", "settle", "evaluate", "verify-run"):
        sub = subs.add_parser(command)
        sub.add_argument("--db", type=Path, required=True)
        sub.add_argument("--synthetic-at", help="ISO timestamp, only on synthetic ledgers")
        if command == "init":
            sub.add_argument("--mode", choices=["formal", "synthetic"], required=True)
            sub.add_argument("--sources", type=Path)
            sub.add_argument("--research-root", type=Path)
        elif command == "collect":
            sub.add_argument("--fixtures", type=Path, required=True)
            sub.add_argument("--history", type=Path)
        elif command == "settle":
            sub.add_argument("--actuals", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "verify-research":
            result = verify_research(args.root)
        else:
            result = {
                "init": init, "collect": collect, "settle": settle, "evaluate": evaluate,
                "verify-run": verify_run,
            }[args.command](args)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"status": "REJECTED", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
