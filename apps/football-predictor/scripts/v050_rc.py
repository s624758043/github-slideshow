"""Default-off, local-only 0.5.0-RC entry point. Run with PYTHONPATH=backend."""

import argparse
import json
import os
import platform
import sqlite3
import sys

# Independent operator command on post-freeze checkouts. The normal runner
# still hashes this entire file; use the frozen commit for old ledgers.
if __name__ == "__main__" and sys.argv[1:2] == ["preflight"]:
    sys.dont_write_bytecode = True
    from v050_rc_preflight import main as evidence_preflight

    raise SystemExit(evidence_preflight(sys.argv[2:]))

from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from app.application import rc050_config, rc050_evaluation, rc050_inputs, rc050_ledger, rc050_model
from app.application.rc050_inputs import (
    IDENTITY, MATCH_CONTEXT, OFFICIAL, canonical, clock, digest, freeze_history,
    information_time, iso, read_bundle, version_time,
)

APP = Path(__file__).resolve().parents[1]
CONFIG_ROOT = APP / "configs"
RESEARCH = APP / "backend/app/application/rc050_research.sha256"
EXPERIMENT_COMMIT = "fbef58ec644edfc27a5c9195731b8d9f6d26bb8f"
PRODUCTION_COMMIT = "58dc23b89dde970eada230206dd874e23c19b6e5"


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
             (rc050_config, rc050_evaluation, rc050_inputs, rc050_ledger, rc050_model)]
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
    if not record or record["code"] != _fingerprint():
        raise ValueError("PROTOCOL_OR_CODE_HASH_CHANGED")
    rules, arms, files = rc050_config.load_config(CONFIG_ROOT)
    if (record.get("config_files") != files or record.get("rules") != rules
            or record.get("elo") != {key: asdict(cfg) for key, cfg in arms}):
        raise ValueError("PROTOCOL_CONFIG_HASH_CHANGED")
    if args.synthetic_at and record["mode"] != "synthetic":
        raise ValueError("NO_CLOCK_OVERRIDE_ON_FORMAL_LEDGER")
    return record, arms


def init(args):
    if args.synthetic_at and args.mode != "synthetic":
        raise ValueError("NO_CLOCK_OVERRIDE_ON_FORMAL_LEDGER")
    now = _now(args)
    rules, arms, files = rc050_config.load_config(CONFIG_ROOT)
    beijing = ZoneInfo(rules["timezone"])
    starts = datetime.combine(now.astimezone(beijing).date() + timedelta(days=1), time(), beijing)
    if args.mode == "formal":
        entries = json.loads(args.sources.read_bytes()) if args.sources else []
        aliases = {(x["country"], x["league_id"]): x["source_name"] for x in entries}
        if (len(aliases) != len(entries) or len(aliases) < rules["league_min"]
                or any(not c or not l or c != c.strip() or l != l.strip()
                       or v not in OFFICIAL for (c, l), v in aliases.items())):
            raise ValueError("FORMAL_REQUIRES_AT_LEAST_EIGHT_EXACT_LOCKED_OFFICIAL_LEAGUES")
        # Freeze the verified references before a formal cohort can begin.
        if not args.research_root:
            raise ValueError("FORMAL_REQUIRES_RESEARCH_SEAL")
    else:
        entries = []
    archive = verify_research(args.research_root) if args.research_root else None
    record = {
        "mode": args.mode, "rules": rules, "code": _fingerprint(), "locked_at": iso(now),
        "starts_at": iso(starts), "config_files": files,
        "sources": sorted(entries, key=canonical), "archive": archive,
        "elo": {key: asdict(cfg) for key, cfg in arms},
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
        protocol, arms = _protocol(db, args)
        if cutoff < clock(protocol["locked_at"]):
            raise ValueError("CUTOFF_BEFORE_PROTOCOL_LOCK")
        if seal := rc050_ledger.get(db, "cohort_seal", 1):
            return _cohort_status(protocol, seal=seal)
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
                if kickoff < clock(protocol["starts_at"]):
                    status = "OUTSIDE_LOCKED_COHORT"
                elif cutoff >= kickoff:
                    status = "MISSED_PREMATCH_NO_BACKFILL"
                elif kickoff - cutoff > timedelta(hours=protocol["rules"]["issue_horizon_hours"]):
                    status = "NOT_IN_ISSUE_HORIZON"
                else:
                    admitted, ambiguous = freeze_history(fixture, history, cutoff)
                    snapshot = {"fixture": fixture, "cutoff": iso(cutoff),
                                "history_bundle_sha256": history_sha, "history": admitted,
                                "ambiguous_history_ids": ambiguous}
                    features = rc050_model.calculate(fixture, admitted, configs=arms)
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        if seal := rc050_ledger.get(db, "cohort_seal", 1):
                            return _cohort_status(protocol, seal=seal)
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
        protocol, _ = _protocol(db, args)
        if now < clock(protocol["locked_at"]):
            raise ValueError("SETTLEMENT_BEFORE_PROTOCOL_LOCK")
        if seal := rc050_ledger.get(db, "cohort_seal", 1):
            return _cohort_status(protocol, seal=seal)
        actuals, sha, rejected = _import(db, protocol, args.actuals, "results", now, "actual")
        outcomes = []
        with db:
            db.execute("BEGIN IMMEDIATE")
            if seal := rc050_ledger.get(db, "cohort_seal", 1):
                return _cohort_status(protocol, seal=seal)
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
            status = _maybe_seal(db, protocol, _now(args), sha)
    return {**status, "results": outcomes, "rejected": rejected}


def _ledger_cohort(db, rules):
    predictions = rc050_ledger.keyed_objects(db, "predictions")
    groups = defaultdict(list)
    for row_id, row in rc050_ledger.keyed_objects(db, "settlements").items():
        groups[row["key"]].append((row_id, row))
    actuals, conflicts = {}, []
    for key, versions in sorted(groups.items()):
        latest = max(version_time(row) for _, row in versions)
        matching = [(i, row) for i, row in versions if version_time(row) == latest]
        chosen_id, chosen = min(matching, key=lambda version: version[0])
        if any(any(row[col] != chosen[col] for col in
                   ("ft_home", "ft_away", "ht_home", "ht_away")) for _, row in matching):
            conflicts.append(key)
        else:
            actuals[chosen_id] = chosen
    keys, observed = rc050_evaluation.common_coverage(
        list(predictions.values()), list(actuals.values()), rules=rules
    )
    return predictions, actuals, conflicts, keys, observed


def _cohort_status(protocol, *, seal=None, observed=None):
    return {
        "mode": protocol["mode"], "status": "SEALED" if seal else "COLLECTING",
        "starts_at": protocol["starts_at"],
        "minimum": rc050_evaluation.thresholds(protocol["rules"]),
        "observed": seal["observed"] if seal else observed,
        **({"cohort_sha256": _hash(seal), "sealed_at": seal["sealed_at"]} if seal else {}),
    }


def _hash(value):
    return digest(canonical(value).encode())


def _maybe_seal(db, protocol, at, bundle_sha):
    # Caller holds an IMMEDIATE transaction. A whole accepted settlement bundle
    # is the predeclared atomic eligibility event, independent of CSV row order.
    rules = protocol["rules"]
    predictions, actuals, conflicts, keys, observed = _ledger_cohort(db, rules)
    if not all(observed[k] >= n for k, n in rc050_evaluation.thresholds(rules).items()):
        return _cohort_status(protocol, observed=observed)
    seal = {
        "sealed_at": iso(at), "protocol_sha256": _hash(protocol),
        "settlement_bundle_sha256": bundle_sha, "observed": observed, "common_keys": keys,
        "prediction_digests": {key: _hash(row) for key, row in predictions.items()},
        "settlement_ids": sorted(actuals), "settlement_conflicts": conflicts,
    }
    rc050_ledger.put(db, "cohort_seal", seal, key=1)
    return _cohort_status(protocol, seal=seal)


def status(args):
    with rc050_ledger.ledger(args.db) as db:
        db.execute("BEGIN")
        protocol, _ = _protocol(db, args)
        seal = rc050_ledger.get(db, "cohort_seal", 1)
        observed = None if seal else _ledger_cohort(db, protocol["rules"])[-1]
        return _cohort_status(protocol, seal=seal, observed=observed)


def evaluate(args):
    with rc050_ledger.ledger(args.db, write=True) as db, db:
        db.execute("BEGIN IMMEDIATE")
        protocol, _ = _protocol(db, args)
        seal = rc050_ledger.get(db, "cohort_seal", 1)
        if not seal:
            return _cohort_status(protocol, observed=_ledger_cohort(db, protocol["rules"])[-1])
        cached = rc050_ledger.get(db, "evaluation", 1)
        if cached is not None:
            if cached["cohort_sha256"] != _hash(seal):
                raise ValueError("EVALUATION_COHORT_HASH_CHANGED")
            return cached
        predictions, actuals, conflicts, keys, observed = _ledger_cohort(db, protocol["rules"])
        if (seal["protocol_sha256"] != _hash(protocol) or keys != seal["common_keys"]
                or observed != seal["observed"]
                or conflicts != seal["settlement_conflicts"] or sorted(actuals) != seal["settlement_ids"]
                or {key: _hash(row) for key, row in predictions.items()} != seal["prediction_digests"]
                or any(row_id != _hash(result) for row_id, result in actuals.items())):
            raise ValueError("SEALED_COHORT_INTEGRITY_FAILURE")
        result = rc050_evaluation.evaluate(
            list(predictions.values()), list(actuals.values()), formal_window_complete=True,
            rules=protocol["rules"],
        )
        if result["hda"]["keys"] != seal["common_keys"]:
            raise ValueError("EVALUATION_COHORT_MISMATCH")
        result.update(_cohort_status(protocol, seal=seal))
        result["settlement_conflicts"] = conflicts
        rc050_ledger.put(db, "evaluation", result, key=1)
        return result


def verify_run(args):
    with rc050_ledger.ledger(args.db) as db:
        protocol, arms = _protocol(db, args)
        count = 0
        for p in rc050_ledger.objects(db, "predictions"):
            snap = rc050_ledger.get(db, "snapshots", p["snapshot_sha256"])
            if (not snap or digest(canonical(snap).encode()) != p["snapshot_sha256"]
                    or digest(canonical(protocol).encode()) != p["protocol_sha256"]
                    or snap["fixture"] != p["fixture"] or snap["cutoff"] != p["cutoff"]
                    or not clock(p["cutoff"]) <= clock(p["issued_at"]) < clock(p["fixture"]["kickoff_at"])):
                raise ValueError("FORECAST_OR_SNAPSHOT_INTEGRITY_FAILURE")
            features = rc050_model.calculate(snap["fixture"], snap["history"], configs=arms)
            if any(p[k] != v for k, v in features.items()):
                raise ValueError("FORECAST_REPRODUCTION_FAILURE")
            count += 1
        return {"forecasts_verified": count, "mode": protocol["mode"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    research = subs.add_parser("verify-research")
    research.add_argument("root", type=Path)
    for command in ("init", "collect", "settle", "status", "evaluate", "verify-run"):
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
                "status": status, "verify-run": verify_run,
            }[args.command](args)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"status": "REJECTED", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
