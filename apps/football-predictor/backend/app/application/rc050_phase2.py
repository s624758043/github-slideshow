"""Ordinary RC task stages. The Phase 3 private lane is not imported here."""

import json
from collections import defaultdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.application import rc050_config, rc050_model, rc050_phase2_metrics as metrics
from app.application.rc050_inputs import (
    IDENTITY, MATCH_CONTEXT, canonical, clock, digest, freeze_history, information_time, iso, version_time,
)
from app.application.rc050_phase2_intake import sync_one
from app.application.rc050_phase2_storage import (
    POLICY, checked_child, load_json, obj_sha, put_json, source_enrollments, state,
)
from app.application.predict import DEFAULT_PARAMS
from app.domain.markets import total_goals_probs
from app.domain.poisson import build_dixon_coles_matrix

ORDINARY_LINES = ("hda", "score", "totals")
ORDINARY_FEATURES = {
    "elo", "dc", "lambdas", "total_intervals", "prediction_failure_reason", "score", "totals", "poisson",
}
_PRIVATE_KEYS = {"single_alpha", "dual_alpha", "independent_convolution"}
_PRIVATE_KEYS.update(a + b for a in "hda" for b in "hda")


def _assert_ordinary(value):
    """Refuse mixed or legacy objects instead of letting them reach public/cached outputs."""
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = key.lower()
            if (lowered in _PRIVATE_KEYS or lowered.startswith(("htft", "private_", "nine_grid"))
                    or lowered.endswith("_htft")):
                raise ValueError("PHASE3_PRIVATE_FIELD_IN_ORDINARY_DATA")
            _assert_ordinary(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _assert_ordinary(child)


def _ft_history(history):
    return [{k: v for k, v in row.items() if not k.startswith("ht_")} for row in history]


def load_policy():
    policy = load_json(POLICY)
    if (policy["schema"] != "rc050-phase2-policy-v1" or policy["promotion"]
            or policy["timezone"] != "Asia/Shanghai"
            or policy["start"] != "next_full_beijing_day_after_first_authorized_run"
            or policy["seal"] != "first_committed_qualifying_results_batch_per_line"
            or policy["htft"] not in {
                "private_prekick_forecast_with_30_history_then_valid_target_label_required", "disabled",
            }
            or set(policy["lines"]) != set(metrics.LINE_NAMES)
            or policy["lines"]["hda"] != {"matches": 500, "leagues": 8, "months": 2}
            or any(set(gate) != {"matches", "leagues", "months"} or any(
                type(v) is not int or v < 1 for v in gate.values()
            ) for gate in policy["lines"].values())):
        raise ValueError("PHASE2_POLICY_CONTRACT_MISMATCH")
    return policy


def anchor(root, *, mode, authorization, runtime, now, qualified):
    with state(root, readonly=True):  # Reject old ledgers before any registration write.
        pass
    dest = checked_child(root, "manifests", "protocol.json")
    policy = load_policy()
    fingerprint = {
        "mode": mode, "runtime": runtime, "policy": policy, "storage_generation": "rc050-phase3",
    }
    if not dest.exists():
        zone = ZoneInfo(policy["timezone"])
        start = datetime.combine(now.astimezone(zone).date() + timedelta(days=1), time(), zone)
        candidate = {**fingerprint, "starts_at": iso(start), "registered_at": iso(now),
                     "initial_authorization_sha256": authorization}
        try:
            put_json(dest, candidate)
        except ValueError:
            # A competing task may have won the first immutable registration.
            if not dest.is_file():
                raise
    lock = load_json(dest)
    if any(lock.get(key) != value for key, value in fingerprint.items()):
        raise ValueError("PHASE2_PINNED_LAUNCH_INPUT_CHANGED")
    source_enrollments(root, obj_sha(lock), new_scope=qualified, auth_sha=authorization, at=now)
    return lock


def _scope(root, lock, qualified):
    stored = source_enrollments(root, obj_sha(lock))
    if not qualified.keys() <= stored.keys() or any(
        stored[key]["mapping"] != mapping for key, mapping in qualified.items()
    ):
        raise ValueError("PHASE2_SOURCE_SCOPE_NOT_ENROLLED")
    return {key: stored[key] for key in qualified}


def _source_key(match):
    return match["country"], match["league_id"], match["source_name"]


def _batches(root, folder, role):
    incoming = checked_child(root, folder, "incoming", role)
    for path in sorted(incoming.glob("*.json")):
        marker = checked_child(root, "raw_sources", "receipts", path.name)
        if marker.is_file():
            batch, receipt = load_json(path), load_json(marker)
            if (batch["role"] != role or batch["receipt_sha256"] != receipt["receipt_sha256"]
                    or batch["evidence_sha256"] != receipt["evidence_manifest_sha256"]
                    or role not in receipt["roles"] or obj_sha(batch) != receipt["batch_sha256"][role]):
                raise ValueError("PHASE2_INTAKE_COMMIT_MISMATCH")
            yield path.name, {**batch, "synced_at": receipt["synced_at"]}


def sync(root, landing, trust, *, qualified, lock, now):
    outcomes = {}
    for path in sorted(trust.glob("*.json")):
        outcomes[path.stem] = sync_one(root, landing, path, qualified=qualified,
                                       mode=lock["mode"], now=now)
    return {"receipts": len(outcomes), "new": sum(v == "SYNCED" for v in outcomes.values())}


def fixtures(root):
    totals = {"fixtures": 0, "history": 0, "rejected": 0, "receipts": 0}
    for role in ("fixtures", "history"):
        for name, batch in _batches(root, "fixtures", role):
            put_json(checked_child(root, "fixtures", "accepted", role, name), batch)
            totals[role] += len(batch["rows"])
            totals["rejected"] += len(batch["rejected"])
            totals["receipts"] += 1
    return totals


def _accepted(root, role):
    rows = []
    for path in sorted(checked_child(root, "fixtures", "accepted", role).glob("*.json")):
        batch, receipt = load_json(path), load_json(checked_child(root, "raw_sources", "receipts", path.name))
        norm = {k: v for k, v in batch.items() if k != "synced_at"}
        if obj_sha(norm) != receipt["batch_sha256"][role] or batch["synced_at"] != receipt["synced_at"]:
            raise ValueError("PHASE2_ACCEPTED_INPUT_HASH_CHANGED")
        rows.extend(batch["rows"])
    return rows


def _latest_fixtures(rows, cutoff):
    groups = defaultdict(list)
    for row in rows:
        if clock(row["collected_at"]) <= cutoff:
            groups[row["key"]].append(row)
    for key, versions in sorted(groups.items()):
        latest_time = max(row["collected_at"] for row in versions)
        latest = [row for row in versions if row["collected_at"] == latest_time]
        exemplar = min(latest, key=canonical)
        if any(any(r[field] != exemplar[field] for field in MATCH_CONTEXT) for r in latest):
            yield key, None
        else:
            yield key, exemplar


def _forecast(fixture, admitted, arms):
    # Keep the frozen math but do not give the ordinary calculator any HT labels.
    # With no valid half-time rows it does not enter the nine-grid computation.
    model = rc050_model.calculate(
        fixture, [{**row, "ht_home": None, "ht_away": None} for row in admitted], configs=arms
    )
    features = {key: model[key] for key in ("elo", "dc", "lambdas", "total_intervals",
                                           "prediction_failure_reason")}
    features.update(score=None, totals=None, poisson=None)
    if features["lambdas"] and features["dc"]:
        lambdas = features["lambdas"]
        matrix = build_dixon_coles_matrix(lambdas["home"], lambdas["away"],
                                          rho=DEFAULT_PARAMS["rho"],
                                          max_goals=DEFAULT_PARAMS["max_goals"],
                                          compute_max=DEFAULT_PARAMS["compute_max"])
        features["score"] = {f"{h}-{a}": float(matrix.full_grid[h, a])
                             for h in range(21) for a in range(21)}
        features["totals"] = total_goals_probs(matrix)
        # Separately derived diagnostic; never blended into, or scored as, the frozen DC/Elo arms.
        pure = build_dixon_coles_matrix(lambdas["home"], lambdas["away"], rho=0.0,
                                        max_goals=DEFAULT_PARAMS["max_goals"],
                                        compute_max=DEFAULT_PARAMS["compute_max"])
        features["poisson"] = {f"{h}-{a}": float(pure.full_grid[h, a])
                               for h in range(21) for a in range(21)}
    _assert_ordinary(features)
    return features


def predict(root, lock, now, qualified):
    """Only accepted fixtures/history; never opens settlements or its SQLite state."""
    _, arms, _ = rc050_config.load_config()
    scope = _scope(root, lock, qualified)
    cutoff = now()
    history = _accepted(root, "history")
    counts = defaultdict(int)

    def blocked(key, match, reason):
        counts[reason] += 1
        outcome = {"key": key, "reason": reason, "fixture_sha256": obj_sha(match)}
        put_json(checked_child(root, "ledger", "prediction_outcomes", f"{obj_sha(outcome)}.json"), outcome)

    for key, f in _latest_fixtures(_accepted(root, "fixtures"), cutoff):
        index = checked_child(root, "predictions", "index", f"{obj_sha(key)}.json")
        if index.exists():
            old = _load_forecast(root, index)
            changed = f is None or any(f[k] != old["fixture"][k] for k in MATCH_CONTEXT)
            if changed:
                blocked(key, f, "fixture_changed_after_freeze")
            else:
                counts["already_frozen"] += 1
            continue
        if f is None:
            blocked(key, f, "fixture_ambiguous")
            continue
        kickoff = clock(f["kickoff_at"])
        enrollment = scope.get(_source_key(f))
        if (enrollment is None or cutoff < clock(enrollment["effective_at"])
                or kickoff <= clock(enrollment["effective_at"])):
            blocked(key, f, "source_not_active_at_cutoff")
            continue
        if kickoff < clock(lock["starts_at"]):
            counts["outside_locked_start"] += 1
            continue
        if cutoff >= kickoff:
            blocked(key, f, "missed_no_backfill")
            continue
        if kickoff - cutoff > timedelta(hours=lock["policy"]["issue_horizon_hours"]):
            counts["outside_issue_horizon"] += 1
            continue
        admitted, ambiguous = freeze_history(f, history, cutoff)
        history_ft = _ft_history(admitted)
        features = _forecast(f, history_ft, arms)
        issued = now()
        if not cutoff <= issued < kickoff:
            blocked(key, f, "missed_no_backfill")
            continue
        snap = {"fixture": f, "history": history_ft, "ambiguous": ambiguous, "cutoff": iso(cutoff),
                "config_sha256": obj_sha(lock["runtime"])}
        _assert_ordinary(snap)
        snap_sha = obj_sha(snap)
        put_json(checked_child(root, "ledger", "snapshots", f"{snap_sha}.json"), snap)
        row = {"key": key, "fixture": f, "features": features, "mode": lock["mode"], "cutoff": iso(cutoff),
               "issued_at": iso(issued), "snapshot_sha256": snap_sha, "protocol_sha256": obj_sha(lock),
               "source_effective_at": enrollment["effective_at"],
               "source_authorization_sha256": enrollment["authorization_sha256"]}
        row_sha = obj_sha(row)
        _assert_ordinary(row)
        put_json(checked_child(root, "predictions", "objects", f"{row_sha}.json"), row)
        if not issued <= now() < kickoff:
            blocked(key, f, "missed_no_backfill")
            continue
        try:
            created = put_json(index, {"key": key, "forecast_sha256": row_sha})
        except ValueError:
            if not index.is_file() or _load_forecast(root, index)["key"] != key:
                raise
            created = False
        counts["frozen" if created else "already_frozen"] += 1
    return {"counts": dict(counts)}


def _load_forecast(root, path):
    index = load_json(path)
    if set(index) != {"key", "forecast_sha256"}:
        raise ValueError("PHASE3_ORDINARY_INDEX_SCHEMA_MISMATCH")
    sha = index["forecast_sha256"]
    row = load_json(checked_child(root, "predictions", "objects", f"{sha}.json"))
    if obj_sha(row) != sha or row["key"] != index["key"] or path.stem != obj_sha(row["key"]):
        raise ValueError("PHASE2_FORECAST_INDEX_HASH_CHANGED")
    if set(row["features"]) != ORDINARY_FEATURES:
        raise ValueError("PHASE3_ORDINARY_FORECAST_SCHEMA_MISMATCH")
    _assert_ordinary(row)
    return row


def _forecasts(root, lock):
    output = {}
    for path in sorted(checked_child(root, "predictions", "index").glob("*.json")):
        row = _load_forecast(root, path)
        if (row["mode"] != lock["mode"]
                or row["protocol_sha256"] != obj_sha(lock) or
                not clock(row["cutoff"]) <= clock(row["issued_at"]) < clock(row["fixture"]["kickoff_at"])):
            raise ValueError("PHASE2_FORECAST_INTEGRITY_FAILURE")
        if row["key"] in output:
            raise ValueError("PHASE2_DUPLICATE_FORECAST_KEY")
        output[row["key"]] = row
    return output


def _active_forecasts(root, lock, qualified):
    scope = _scope(root, lock, qualified)
    active = {}
    for key, forecast in _forecasts(root, lock).items():
        match = forecast["fixture"]
        row = scope.get(_source_key(match))
        if (row is not None and forecast.get("source_effective_at") == row["effective_at"]
                and forecast.get("source_authorization_sha256") == row["authorization_sha256"]
                and clock(forecast["cutoff"]) >= clock(row["effective_at"])
                and clock(match["kickoff_at"]) > clock(row["effective_at"])):
            active[key] = forecast
    return active


def public_forecast(root, lock, key):
    """Ordinary reader/export API, with no route or capability to the HTFT root."""
    path = checked_child(root, "predictions", "index", f"{obj_sha(key)}.json")
    row = _load_forecast(root, path)
    if (row["key"] != key or row["mode"] != lock["mode"]
            or row["protocol_sha256"] != obj_sha(lock)
            or not clock(row["cutoff"]) <= clock(row["issued_at"]) < clock(row["fixture"]["kickoff_at"])):
        raise ValueError("PHASE2_FORECAST_INTEGRITY_FAILURE")
    return row


def _latest_actuals(db):
    groups = defaultdict(list)
    for (body,) in db.execute("SELECT body FROM batches ORDER BY seq"):
        for row in json.loads(body)["actuals"]:
            groups[row["key"]].append(row)
    actuals, conflicts = {}, 0
    for key, entries in groups.items():
        current = max(map(version_time, entries))
        latest = [row for row in entries if version_time(row) == current]
        chosen = min(latest, key=canonical)
        if any(any(row[k] != chosen[k] for k in
                   (*MATCH_CONTEXT, "ft_home", "ft_away", "ht_home", "ht_away")) for row in latest):
            conflicts += 1
        else:
            actuals[key] = chosen
    return actuals, conflicts


def _read_record(db, table, line):
    assert table in ("line_seals", "reports")
    row = db.execute(f"SELECT body FROM {table} WHERE line=?", (line,)).fetchone()
    return json.loads(row[0]) if row else None


def _materialize_seals(root, db):
    for line, raw in db.execute("SELECT line,body FROM line_seals"):
        if line not in ORDINARY_LINES:
            raise ValueError("PHASE3_FORBIDS_LEGACY_SHARED_HTFT_SEAL")
        record = json.loads(raw)
        _assert_ordinary(record)
        for role, value in record["input_hashes"].items():
            body = record["inputs"][role]
            if obj_sha(body) != value:
                raise ValueError("PHASE2_SEALED_INPUT_MISMATCH")
            put_json(checked_child(root, "ledger", "seals", "inputs", f"{value}.json"), body)
        metadata = {k: v for k, v in record.items() if k != "inputs"}
        put_json(checked_child(root, "manifests", "line_seals", f"{line}.json"), metadata)


def results(root, lock, now, qualified):
    """Ingest ordered result receipts; seal each line in its own first crossing batch."""
    counts = defaultdict(int)
    # Process normalized files in the immutable observation order committed by sync.
    ordered = sorted(_batches(root, "settlements", "results"), key=lambda item: (item[1]["synced_at"], item[0]))
    pred = None
    for name, batch in ordered:
        with state(root) as db, db:
            db.execute("BEGIN IMMEDIATE")
            key = name[:-5]
            if db.execute("SELECT 1 FROM batches WHERE receipt=?", (key,)).fetchone():
                counts["already_committed"] += 1
                continue
            if pred is None:
                pred = _active_forecasts(root, lock, qualified)
            admitted = []
            rejected = list(batch["rejected"])
            at = now()
            for row in batch["rows"]:
                f = pred.get(row["key"])
                if f is None:
                    reason = "NO_FROZEN_PREDICTION"
                elif any(row[k] != f["fixture"][k] for k in (*IDENTITY, *MATCH_CONTEXT)):
                    reason = "ACTUAL_FIXTURE_IDENTITY_CONFLICT"
                elif information_time(row) > at:
                    reason = "ACTUAL_NOT_YET_AVAILABLE"
                else:
                    admitted.append(row)
                    continue
                rejected.append({"key": row["key"], "reason": reason})
            evidence = {"receipt": key, "bundle_sha256": batch["bundle_sha256"],
                        "actuals": admitted, "rejected": rejected}
            _assert_ordinary(evidence)
            db.execute("INSERT INTO batches(receipt,body) VALUES(?,?)", (key, canonical(evidence)))
            actuals, conflicts = _latest_actuals(db)
            for line in ORDINARY_LINES:
                gate = lock["policy"]["lines"][line]
                if _read_record(db, "line_seals", line):
                    continue
                keys, counts_line, excluded = metrics.members(line, pred, actuals, qualified)
                if all(counts_line[field] >= count for field, count in gate.items()):
                    # Including full selected versions in the transaction makes the
                    # seal reconstructible even after later corrections.
                    inputs = {"predictions": {i: pred[i] for i in keys},
                              "settlements": {i: actuals[i] for i in keys}}
                    seal = {"line": line, "mode": lock["mode"], "keys": keys, "observed": counts_line,
                            "exclusions": excluded, "settlement_conflicts": conflicts,
                            "settlement_receipt": key, "sealed_at": iso(at),
                            "protocol_sha256": obj_sha(lock),
                            "input_hashes": {role: obj_sha(body) for role, body in inputs.items()},
                            "inputs": inputs}
                    _assert_ordinary(seal)
                    db.execute("INSERT INTO line_seals VALUES(?,?)", (line, canonical(seal)))
                    counts[f"sealed_{line}"] += 1
            counts["accepted"] += len(admitted)
            counts["rejected"] += len(rejected)
            counts["committed"] += 1
    with state(root, readonly=True) as db:
        for (raw,) in db.execute("SELECT body FROM batches"):
            batch = json.loads(raw)
            put_json(checked_child(root, "settlements", "batches", f"{batch['receipt']}.json"), batch)
        _materialize_seals(root, db)
    return {"counts": dict(counts), "receipts": len(ordered)}


def evaluate(root, lock, qualified):
    """Count-only for open leaves; one transaction/cached report per sealed leaf."""
    overview = {}
    with state(root) as db, db:
        db.execute("BEGIN IMMEDIATE")
        preds = None
        for line in ORDINARY_LINES:
            gate = lock["policy"]["lines"][line]
            seal = _read_record(db, "line_seals", line)
            if not seal:
                if preds is None:
                    preds = _active_forecasts(root, lock, qualified)
                    actuals, conflicts = _latest_actuals(db)
                _, counts, excluded = metrics.members(line, preds, actuals, qualified)
                overview[line] = {"status": "COLLECTING",
                                  "observed": counts, "minimum": gate,
                                  "exclusions": excluded, "settlement_conflicts": conflicts}
                continue
            metadata = {k: v for k, v in seal.items() if k != "inputs"}
            _assert_ordinary(seal)
            seal_sha = obj_sha(metadata)
            cached = _read_record(db, "reports", line)
            if not cached:
                data = seal["inputs"]
                if (seal["protocol_sha256"] != obj_sha(lock)
                        or any(obj_sha(data[role]) != h for role, h in seal["input_hashes"].items())):
                    raise ValueError("PHASE2_SEALED_INPUT_MISMATCH")
                report = metrics.score_line(line, data["predictions"], data["settlements"], seal["keys"])
                cached = {"line": line, "status": "EVALUATED", "seal_sha256": seal_sha,
                          "mode": lock["mode"], "formal": lock["mode"] == "formal",
                          "promotion_authorized": False, "observed": seal["observed"],
                          "coverage_exclusions": seal["exclusions"], "metrics": report}
                db.execute("INSERT INTO reports VALUES(?,?)", (line, canonical(cached)))
            if cached["seal_sha256"] != seal_sha:
                raise ValueError("PHASE2_REPORT_SEAL_MISMATCH")
            _assert_ordinary(cached)
            overview[line] = cached
    # File exports are idempotent and can be repaired on retry after DB commit.
    for line, report in overview.items():
        if report["status"] == "EVALUATED":
            put_json(checked_child(root, "evaluations", f"{line}.json"), report)
    return {"mode": lock["mode"], "formal_sample_count": (
        overview["hda"]["observed"]["matches"] if lock["mode"] == "formal" else 0
    ), "lines": overview}


def quality(root, now, policy):
    report = {}
    for task, age in policy["health_max_age_hours"].items():
        events = [load_json(path) for path in checked_child(root, "ledger", "events", task).glob("*.json")]
        last = max(events, key=lambda row: row["at"], default=None)
        good = max((x["at"] for x in events if x["status"] == "SUCCEEDED"), default=None)
        report[task] = {"last_success": good, "last_attempt": last["at"] if last else None,
                        "last_status": last["status"] if last else None,
                        "stale": good is None or now - clock(good) > timedelta(hours=age)}
    return report


def audit_captures(root):
    """Verify the newest independently trusted capture per source without scoring."""
    latest = {}
    for path in checked_child(root, "raw_sources", "receipts").glob("*.json"):
        receipt = load_json(path)
        name = receipt["source_name"]
        if name not in latest or (receipt["synced_at"], receipt["receipt_id"]) > (
                latest[name]["synced_at"], latest[name]["receipt_id"]):
            latest[name] = receipt
    for receipt in latest.values():
        sha = receipt["evidence_manifest_sha256"]
        path = checked_child(root, "raw_sources", "manifests", f"{sha}.json")
        raw = path.read_bytes()
        if digest(raw) != sha:
            raise ValueError("PHASE2_STORED_EVIDENCE_CHECKSUM_MISMATCH")
        for item in json.loads(raw)["captures"]:
            raw_path = checked_child(root, "raw_sources", "raw", item["sha256"])
            if raw_path.stat().st_size != item["size_bytes"] or digest(raw_path.read_bytes()) != item["sha256"]:
                raise ValueError("PHASE2_STORED_CAPTURE_CHECKSUM_MISMATCH")
    return {name: {"last_verified_sync": row["synced_at"], "roles": row["roles"]}
            for name, row in sorted(latest.items())}
