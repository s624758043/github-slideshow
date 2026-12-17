"""Offline evidence checks. No runner, scheduler, ACL probes, databases or approvals."""

import argparse
import hashlib
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

FROZEN = "005b732e98a7ae48549d7c41ebe1f1b443a28f70"
CANDIDATE_SCHEMA = "rc050-candidate-gate-register-v1"
CLOUD_SCHEMA = "rc050-cloud-candidate-gate-v1"
CLOUD_GATES = ("CLOUD-01", "CLOUD-02", "CLOUD-03", "CLOUD-04", "CLOUD-05", "CLOUD-06")
CLOUD_TASKS = tuple(f"CLOUD-{role.upper()}" for role in ("fixtures", "predict", "results", "quality", "evaluate", "sync"))
CLOUD_TASK_FIELDS = (
    "deployment_state", "service_name", "execution_identity", "user_or_service_account", "executable",
    "arguments", "working_directory", "python_version", "dependencies", "tzdata_version",
    "execution_permissions", "log_path", "schedule", "last_run_result", "enabled",
)
CODE_ISOLATION = "HTFT-CODE-ISOLATION"
OPERATIONAL_SECURITY = "HTFT-OPERATIONAL-SECURITY"
REPO = Path(__file__).resolve().parents[3]
CODE_PATHS = (
    "apps/football-predictor/backend/app/application/rc050_htft_access.py",
    "apps/football-predictor/backend/app/application/rc050_htft_private.py",
    "apps/football-predictor/backend/app/application/rc050_phase2.py",
    "apps/football-predictor/backend/app/application/rc050_phase2_storage.py",
)
PRODUCTION_PATHS = (
    "apps/football-predictor/backend/app/application/predict.py",
    "apps/football-predictor/backend/app/domain",
)
ROLES = ("fixtures", "predict", "results", "quality", "evaluate", "sync")
HEALTH = dict(zip(ROLES, (36, 3, 36, 6, 36, 6), strict=True))
STATUSES = {"MISSING", "PENDING", "VERIFIED", "REJECTED"}
REQUIREMENTS = {
    "SOURCE-01": "数据来源负责人",
    **{f"WIN-{r.upper()}": "Windows 管理员" for r in ROLES},
    **{f"TASK-{r.upper()}": "项目负责人" for r in ROLES},
    "STORAGE-01": "Windows 管理员",
    "HTFT-01": "项目负责人／Windows 管理员",
    "TRANSFER-01": "数据来源负责人／同步负责人",
    "BACKUP-01": "Windows 管理员／灾备负责人",
    "APPROVAL-01": "项目负责人",
    "GATE-01": "项目负责人",
}
COMMON = {"evidence_id", "requirement_id", "owner", "evidence_path", "sha256", "verified_at",
          "status", "reviewer", "notes"}
SHA = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
SID = re.compile(r"S-\d+(?:-\d+){2,15}\Z", re.I)
DEFAULT_PACK = Path("/cursor/stores/self/docs/go_live")
SOURCE_FIELDS = (
    "country", "league_id", "source_name", "official_url", "official_match_id", "season_id",
    "home_team_id", "away_team_id", "kickoff_at", "match_timezone", "schedule_observed_at",
    "completed_at_90", "result_available_at", "captured_at", "raw_sha256",
    "qualification_approver", "approved_at", "effective_at", "origin",
)
WINDOWS_FIELDS = (
    "deployment_state", "task_name", "task_path", "sid", "logon_type", "run_level", "executable",
    "arguments", "working_directory", "python_version", "dependencies", "tzdata_version",
    "execution_rights", "log_path", "last_run_result", "enabled",
)
STORAGE_PATHS = (
    "storage", "raw_evidence", "predictions", "settlements", "htft", "landing", "trust",
)
HTFT_NEGATIVE_ROLES = (
    "fixtures", "ordinary_predict", "results", "quality", "non_htft_evaluate", "sync", "ordinary_backup_reader",
)


def _pairs(items):
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("duplicate_json_key")
    return value


def _constant(_):
    raise ValueError("invalid_json_constant")


def _load(raw):
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)


def _hex(value, pattern=SHA):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _text(x):
    return isinstance(x, str) and bool(x.strip()) and x == x.strip()


def _present(x):
    return x is not None and x != "" and x != [] and x != {}


def _instant(value, *, utc=True):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("offset_aware_timestamp_required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None or (utc and parsed.utcoffset() != timedelta()):
        raise ValueError("utc_timestamp_required")
    return parsed.astimezone(timezone.utc)


def _restricted_path(root, value):
    if root is None or not _text(value) or "\\" in value or PureWindowsPath(value).drive:
        raise ValueError("restricted_path_required")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts or str(relative) == ".":
        raise ValueError("unsafe_evidence_path")
    path = root / relative
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("unsafe_or_missing_evidence_file")
    return path


def _bounded_read(path):
    if not path.is_file():
        raise ValueError("not_an_evidence_file")
    with path.open("rb") as file:
        data = file.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("evidence_metadata_too_large")
    return data


def _file_sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _https(url):
    if not _text(url):
        return False
    parsed = urlparse(url)
    return bool(parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password)


def _required(checks, keys):
    return [f"required:{key}" for key in keys if not _present(checks.get(key))]


def _windows_path(value):
    return _text(value) and PureWindowsPath(value).is_absolute()


def _task_path(value):
    return _text(value) and value.startswith("\\") and not value.endswith("\\")


def _actual_event_checks(fields, now):
    kickoff = _instant(fields["kickoff_at"], utc=False)
    zone = ZoneInfo(fields["match_timezone"])
    scheduled = _instant(fields["schedule_observed_at"])
    end = _instant(fields["completed_at_90"])
    available = _instant(fields["result_available_at"])
    captured = _instant(fields["captured_at"])
    approved, activates = _instant(fields["approved_at"]), _instant(fields["effective_at"])
    return (datetime.fromisoformat(fields["kickoff_at"]).utcoffset() in
            (timedelta(), kickoff.astimezone(zone).utcoffset())
            and scheduled < kickoff < end <= available <= captured <= approved <= activates <= now)


def _check(requirement, c, evidence, candidate, now):
    """Checks supplied attestations, never runs live checks or issues approval."""
    def fields(keys, attachments, predicate):
        missing = _required(c, keys)
        missing += [f"attachment:{name}" for name in attachments if name not in evidence]
        if missing:
            return missing
        try:
            return [] if predicate() else ["field_or_evidence_check_failed"]
        except (ValueError, KeyError, TypeError, OverflowError):
            return ["field_or_evidence_check_failed"]

    def affirmative(*keys):
        return all(c[k] is True for k in keys)

    if requirement == "SOURCE-01":
        return fields(SOURCE_FIELDS, ("official_schedule", "regulation_completion", "version_receipt",
                                      "raw", "data_rights", "source_approval"), lambda: (
            all(_text(c[k]) for k in SOURCE_FIELDS) and _https(c["official_url"])
            and c["origin"] == "official_live_capture" and c["home_team_id"] != c["away_team_id"]
            and _hex(c["raw_sha256"]) and c["raw_sha256"] == evidence["raw"]
            and _actual_event_checks(c, now)
        ))
    if requirement.startswith("WIN-"):
        role = requirement[4:].lower()
        state = c.get("deployment_state")
        if state == "NOT_DEPLOYED":
            # An absent task has no runtime identity. Recording that fact is not acceptance.
            return ["not_deployed"]
        enabled = {"DEPLOYED_DISABLED": False, "DEPLOYED_ENABLED": True}.get(state)
        if enabled is None:
            return ["deployment_state_unrecognized"]
        return fields(WINDOWS_FIELDS, ("task_definition", "runtime_inventory", "execution_rights"), lambda: (
            c["enabled"] is enabled
            and _task_path(c["task_path"]) and PureWindowsPath(c["task_path"]).name == c["task_name"]
            and _hex(c["sid"], SID) and c["logon_type"] in {"InteractiveToken", "S4U", "Password"}
            and c["run_level"] == "LeastPrivilege"
            and all(_windows_path(c[k]) for k in ("executable", "working_directory", "log_path"))
            and PureWindowsPath(c["executable"]).suffix.lower() == ".exe"
            and _text(c["python_version"]) and _text(c["tzdata_version"])
            and isinstance(c["dependencies"], dict)
            and all(_text(k) and _text(v) for k, v in c["dependencies"].items())
            and c["execution_rights"] == "VERIFIED_LEAST_PRIVILEGE"
            and ((type(c["last_run_result"]) is int and c["last_run_result"] == 0) if enabled else
                 ((type(c["last_run_result"]) is int and c["last_run_result"] in (0, 0x41303))
                  or c["last_run_result"] == "NEVER_RUN"))
            and isinstance(c["arguments"], list) and len(c["arguments"]) == 6
            and _windows_path(c["arguments"][0])
            and PureWindowsPath(c["arguments"][0]).name == "v050_rc_phase2.py"
            and c["arguments"][1:3] == ["run-task", "--registration"] and _windows_path(c["arguments"][3])
            and c["arguments"][4:] == ["--task", role]
        ))
    if requirement.startswith("TASK-"):
        role = requirement[5:].lower()
        return fields(("role", "purpose", "scope", "sid", "task_path", "approved_by", "effective_at", "valid_until"),
                      ("task_grant",), lambda: (
            c["role"] == role and _text(c["purpose"]) and _text(c["scope"])
            and _hex(c["sid"], SID) and _task_path(c["task_path"])
            and _text(c["approved_by"]) and _instant(c["effective_at"]) <= now < _instant(c["valid_until"])
        ))
    if requirement == "STORAGE-01":
        return fields(("filesystem", "storage_id", "owner", "paths", "least_privilege", "negative_acl"),
                      ("registration", "acl_export", "positive_acl_log", "negative_acl_log"), lambda: (
            c["filesystem"] == "NTFS" and _text(c["storage_id"]) and _text(c["owner"])
            and isinstance(c["paths"], dict) and set(c["paths"]) == set(STORAGE_PATHS)
            and all(_windows_path(p) for p in c["paths"].values())
            and len({PureWindowsPath(p) for p in c["paths"].values()}) == len(STORAGE_PATHS)
            and not any(
                left == right or left.is_relative_to(right) or right.is_relative_to(left)
                for left, right in ((PureWindowsPath(c["paths"][a]), PureWindowsPath(c["paths"][b]))
                                    for a, b in (("storage", "landing"), ("storage", "trust"),
                                                 ("landing", "trust"), ("htft", "predictions"),
                                                 ("htft", "settlements")))
            )
            and affirmative("least_privilege", "negative_acl")
        ))
    if requirement == "HTFT-01":
        return fields(("implementation_commit", "private_path", "private_index", "writer_sid", "evaluator_sid",
                       "negative_tests", "ordinary_seals_exclude_nine_grid", "isolated_restore_verified"),
                      ("implementation_review", "positive_acl_log", "negative_acl_log", "seal_inspection",
                       "restore_acl_log"), lambda: (
            c["implementation_commit"] == candidate != FROZEN
            and _windows_path(c["private_path"]) and _windows_path(c["private_index"])
            and PureWindowsPath(c["private_index"]) != PureWindowsPath(c["private_path"])
            and PureWindowsPath(c["private_index"]).is_relative_to(PureWindowsPath(c["private_path"]))
            and _hex(c["writer_sid"], SID) and _hex(c["evaluator_sid"], SID)
            and c["writer_sid"].upper() != c["evaluator_sid"].upper()
            and isinstance(c["negative_tests"], dict)
            and all(c["negative_tests"].get(role) == "ACCESS_DENIED" for role in HTFT_NEGATIVE_ROLES)
            and affirmative("ordinary_seals_exclude_nine_grid", "isolated_restore_verified")
        ))
    if requirement == "TRANSFER-01":
        return fields(("source_qualification_evidence_id", "country", "league_id", "source_name",
                       "original_sha256", "sender_sha256", "received_sha256",
                       "capture_at", "received_at", "sender_owner", "receiver_owner", "hash_issuer",
                       "replay", "rejection_recorded", "gap_recorded", "health_hours"),
                      ("raw", "independent_receipt", "replay_log", "rejection_log", "gap_log"), lambda: (
            all(_text(c[k]) for k in ("source_qualification_evidence_id", "country", "league_id", "source_name"))
            and c["original_sha256"] == c["sender_sha256"] == c["received_sha256"] == evidence["raw"]
            and _instant(c["capture_at"]) <= _instant(c["received_at"]) <= now
            and all(_text(c[k]) for k in ("sender_owner", "receiver_owner", "hash_issuer"))
            and c["hash_issuer"] != c["sender_owner"]
            and c["replay"] == "NO_DUPLICATE"
            and affirmative("rejection_recorded", "gap_recorded")
            and c["health_hours"] == HEALTH
        ))
    if requirement == "BACKUP-01":
        return fields(("backup_id", "backup_completed_at", "restore_completed_at", "backup_objects",
                       "isolated_restore", "hashes_match", "no_recompute_or_reopen"),
                      ("backup_manifest", "restore_log", "restore_acl_log"), lambda: (
            _text(c["backup_id"]) and _instant(c["backup_completed_at"]) <= _instant(c["restore_completed_at"]) <= now
            and isinstance(c["backup_objects"], list)
            and set(c["backup_objects"]) >= {"protocol", "qualifications", "receipts", "state",
                                             "predictions", "seals", "reports", "private_htft"}
            and affirmative("isolated_restore", "hashes_match", "no_recompute_or_reopen")
        ))
    if requirement == "APPROVAL-01":
        return fields(("candidate", "owner_approval", "htft_storage_approval", "registration_approval"),
                      ("explicit_user_approval", "private_htft_approval", "registration_approval"), lambda: (
            c["candidate"] == candidate and affirmative("owner_approval", "htft_storage_approval", "registration_approval")
        ))
    return fields(("candidate", "decision", "protocol_unchanged", "explicit_handoff_only"),
                  ("final_review", "freeze_review"), lambda: (
        c["candidate"] == candidate and c["decision"] == "READY"
        and affirmative("protocol_unchanged", "explicit_handoff_only")
    ))


def _git(args):
    completed = subprocess.run(["git", "-C", str(REPO), *args], check=False, capture_output=True)
    if completed.returncode != 0:
        raise subprocess.CalledProcessError(completed.returncode, args, completed.stdout, completed.stderr)
    return completed.stdout


def observe_commit(rev, production_baseline):
    """Read a commit's identity. This does not check out or write."""
    commit = _git(["rev-parse", "--verify", f"{rev}^{{commit}}"]).decode().strip()
    parent = _git(["rev-parse", "--verify", f"{commit}^"]).decode().strip()
    protocol = _git(["cat-file", "blob", f"{commit}:apps/football-predictor/configs/protocols/v050-rc-phase2.v1.json"])
    manifest = {}
    for rel in CODE_PATHS:
        manifest[rel] = hashlib.sha256(_git(["cat-file", "blob", f"{commit}:{rel}"])).hexdigest()
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    compared = subprocess.run(
        ["git", "-C", str(REPO), "diff", "--exit-code", production_baseline, commit, "--", *PRODUCTION_PATHS],
        check=False, capture_output=True)
    if compared.returncode not in (0, 1):
        raise subprocess.CalledProcessError(compared.returncode, "git diff", compared.stdout, compared.stderr)
    return {"commit": commit, "parent": parent, "protocol_sha256": hashlib.sha256(protocol).hexdigest(),
            "production_baseline": production_baseline, "production_tree_unchanged": compared.returncode == 0,
            "code_sha256": hashlib.sha256(encoded).hexdigest()}


def _candidate_header(doc, candidate, observation):
    issues = []
    if doc.get("target_commit") != candidate:
        issues.append("commit_target_mismatch")
    if not _hex(doc.get("parent_commit"), COMMIT):
        issues.append("parent_commit_invalid")
    if not _hex(doc.get("phase2_protocol_sha256")) or not _hex(doc.get("code_sha256")):
        issues.append("recorded_digest_invalid")
    if not _hex(doc.get("production_baseline"), COMMIT):
        issues.append("production_baseline_invalid")
    if list(doc.get("formal_launch_requirements") or []) != list(REQUIREMENTS):
        issues.append("formal_launch_requirements_mismatch")
    if not observation:
        issues.append("commit_observation_missing")
    elif observation.get("error"):
        issues.append(observation["error"])
    else:
        if observation.get("commit") != doc.get("target_commit"):
            issues.append("commit_target_mismatch")
        if observation.get("parent") != doc.get("parent_commit"):
            issues.append("parent_commit_mismatch")
        if observation.get("protocol_sha256") != doc.get("phase2_protocol_sha256"):
            issues.append("protocol_hash_mismatch")
        if observation.get("production_baseline") != doc.get("production_baseline"):
            issues.append("production_baseline_mismatch")
        if observation.get("production_tree_unchanged") is not True:
            issues.append("production_baseline_drift")
        if observation.get("code_sha256") != doc.get("code_sha256"):
            issues.append("code_digest_mismatch")
    return issues


def review(pack=None, *, register_path=None, evidence_root=None, trusted_sha=None, candidate=FROZEN,
           observation=None, now=None):
    """Return sanitized blockers; do not mutate claimed evidence states."""
    now = now or datetime.now(timezone.utc)
    records, structural = {}, []
    sealed_register = False
    candidate_schema = False
    frozen_target = candidate == FROZEN
    code_blocks = False
    try:
        raw = _bounded_read(Path(register_path) if register_path else pack / "register.json")
        sealed_register = _hex(trusted_sha) and hashlib.sha256(raw).hexdigest() == trusted_sha
        doc = _load(raw)
        if doc.get("schema") == CLOUD_SCHEMA:
            return review_cloud(doc, candidate=candidate, observation=observation,
                                evidence_root=evidence_root, now=now)
        candidate_schema = doc.get("schema") == CANDIDATE_SCHEMA
        if candidate_schema:
            if not _hex(candidate, COMMIT) or not isinstance(doc.get("records"), list):
                raise ValueError("invalid_register")
            structural.extend(_candidate_header(doc, candidate, observation))
            frozen_target = doc.get("target_commit") == FROZEN
        elif (doc["schema"] != "rc050-go-live-register-v1" or not _hex(candidate, COMMIT)
                or doc["target_commit"] != candidate or not isinstance(doc["records"], list)):
            raise ValueError("invalid_register")
        allowed = set(REQUIREMENTS) | ({CODE_ISOLATION, OPERATIONAL_SECURITY} if candidate_schema else set())
        allowed_status = STATUSES | ({"CODE_PASS"} if candidate_schema else set())
        used = set()
        for row in doc["records"]:
            if (not isinstance(row, dict) or set(row) != COMMON or row["requirement_id"] not in allowed
                    or not _text(row["evidence_id"]) or row["evidence_id"] in used
                    or row["requirement_id"] in records or row["status"] not in allowed_status):
                raise ValueError("invalid_register_record")
            if row["requirement_id"] != CODE_ISOLATION and row["status"] == "CODE_PASS":
                raise ValueError("invalid_register_record")
            records[row["requirement_id"]] = row
            used.add(row["evidence_id"])
    except (OSError, ValueError, KeyError, TypeError):
        records.clear()
        structural = ["register_missing_or_invalid"]
        candidate_schema = False
        code_blocks = False
        frozen_target = candidate == FROZEN

    safe_root = None
    if evidence_root is not None:
        path = evidence_root.absolute()
        if path.is_dir() and path.resolve() == path:
            safe_root = path
    checked, items = {}, {}
    listed = dict(REQUIREMENTS)
    if candidate_schema:
        listed[CODE_ISOLATION] = "项目负责人"
        listed[OPERATIONAL_SECURITY] = "项目负责人／Windows 管理员"
    for requirement, owner in listed.items():
        row = records.get(requirement)
        state = row["status"] if row else "MISSING"
        issues = []
        if requirement == CODE_ISOLATION:
            tied = state == "CODE_PASS" and not structural
            if not tied:
                code_blocks = True
                issues.append("code_isolation_not_recorded" if state != "CODE_PASS"
                              else "code_result_not_tied_to_target_commit")
            items[requirement] = {"requirement_id": requirement, "owner": owner,
                                  "status": "CODE_PASS" if tied else "REJECTED",
                                  "code_result": "PASS" if tied else "FAIL",
                                  "formal_acceptance": False, "accepted": False, "issues": issues}
            continue
        if requirement == OPERATIONAL_SECURITY:
            issues.append("windows_dacl_formal_path_independent_grant_user_approval_"
                          "security_approval_negative_test_or_isolated_restore_missing")
            if state == "VERIFIED":
                issues.append("operational_security_not_attested")
            else:
                issues.append(f"evidence_{state.lower()}")
            items[requirement] = {"requirement_id": requirement, "owner": owner,
                                  "status": "REJECTED" if state == "VERIFIED" else state,
                                  "formal_acceptance": False, "accepted": False, "issues": issues}
            continue
        if state != "VERIFIED":
            issues.append(f"evidence_{state.lower()}")
        else:
            try:
                if not sealed_register:
                    issues.append("independent_register_sha256_required")
                if not _text(row["owner"]) or not _text(row["reviewer"]) or _instant(row["verified_at"]) > now:
                    issues.append("owner_reviewer_or_verification_time_invalid")
                content = _bounded_read(_restricted_path(safe_root, row["evidence_path"]))
                if hashlib.sha256(content).hexdigest() != row["sha256"]:
                    raise ValueError("attestation_digest_mismatch")
                doc = _load(content)
                if (doc["schema"] != "rc050-go-live-attestation-v1" or doc["candidate"] != candidate
                        or doc["classification"] != "formal_operational" or doc["evidence_id"] != row["evidence_id"]
                        or doc["requirement_id"] != requirement or not isinstance(doc["checks"], dict)):
                    raise ValueError("attestation_identity_mismatch")
                digests = {}
                for name, artifact in doc["attachments"].items():
                    if (not _hex(artifact["sha256"]) or
                            _file_sha(_restricted_path(safe_root, artifact["path"])) != artifact["sha256"]):
                        raise ValueError("referenced_evidence_digest_mismatch")
                    digests[name] = artifact["sha256"]
                issues.extend(_check(requirement, doc["checks"], digests, candidate, now))
                if not issues:
                    checked[requirement] = (row["evidence_id"], doc["checks"])
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
                issues.append("protected_attestation_or_attachment_missing_invalid")
        if requirement == "HTFT-01" and frozen_target:
            issues.append("frozen_commit_shares_private_htft_payload_and_seals")
        effective = "REJECTED" if state == "VERIFIED" and issues else state
        items[requirement] = {"requirement_id": requirement, "owner": owner, "status": effective,
                              "accepted": not issues, "issues": issues}
        if requirement == "SOURCE-01":
            items[requirement]["required_fields"] = list(SOURCE_FIELDS)
        elif requirement.startswith("WIN-"):
            items[requirement]["required_fields"] = ["deployment_state"] if "not_deployed" in issues else list(WINDOWS_FIELDS)
        elif requirement.startswith("TASK-"):
            items[requirement]["required_fields"] = [
                "role", "purpose", "scope", "sid", "task_path", "approved_by", "effective_at", "valid_until"]

    def cross(requirement, valid, issue):
        if not valid:
            items[requirement]["issues"].append(issue)
            items[requirement]["accepted"] = False
            items[requirement]["status"] = "REJECTED"

    for role in ROLES:
        win, task = (f"{part}-{role.upper()}" for part in ("WIN", "TASK"))
        win_checks = checked[win][1] if win in checked else None
        if task in checked and win_checks and win_checks.get("deployment_state") != "NOT_DEPLOYED":
            cross(task, all(checked[task][1][k] == win_checks[k] for k in ("sid", "task_path")),
                  "task_grant_does_not_match_deployed_identity")
        if win_checks and win_checks.get("deployment_state") == "DEPLOYED_ENABLED":
            cross(win, task in checked and "STORAGE-01" in checked and "APPROVAL-01" in checked
                  and all(checked[task][1][k] == win_checks[k] for k in ("sid", "task_path")),
                  "enabled_task_missing_independent_grant_storage_or_approval")
    if "WIN-PREDICT" in checked:
        sid = checked["WIN-PREDICT"][1]["sid"]
        cross("WIN-PREDICT", not any(sid.upper() == checked[key][1]["sid"].upper()
                                     for key in ("WIN-RESULTS", "WIN-EVALUATE", "WIN-SYNC") if key in checked),
              "predict_sid_not_separate")
    if "HTFT-01" in checked:
        htft = checked["HTFT-01"][1]
        cross("HTFT-01", "STORAGE-01" in checked and
              PureWindowsPath(htft["private_path"]) == PureWindowsPath(checked["STORAGE-01"][1]["paths"]["htft"])
              and not any(checked[key][1]["sid"].upper() in
                          {htft["writer_sid"].upper(), htft["evaluator_sid"].upper()}
                          for key in (f"WIN-{role.upper()}" for role in ROLES) if key in checked),
              "private_htft_path_or_principal_not_separate")
    if "TRANSFER-01" in checked:
        transfer = checked["TRANSFER-01"][1]
        source = checked.get("SOURCE-01")
        cross("TRANSFER-01", source is not None and transfer["source_qualification_evidence_id"] == source[0]
              and all(transfer[k] == source[1][k] for k in ("country", "league_id", "source_name"))
              and _instant(transfer["capture_at"]) >= _instant(source[1]["effective_at"]),
              "transfer_not_bound_to_qualified_source")
    for item in items.values():
        if item["requirement_id"].startswith("WIN-"):
            item["formal_acceptance"] = item["accepted"] and "not_deployed" not in item["issues"]
    launch = [item for item in items.values() if item["requirement_id"] != CODE_ISOLATION]
    blocked = bool(structural or code_blocks or any(not item["accepted"] for item in launch))
    return {"status": "BLOCKED" if blocked else "READY", "read_only": True, "issues": structural,
            "requirements": list(items.values())}


def cloud_task_issues(checks):
    state = checks.get("deployment_state")
    if state == "NOT_DEPLOYED":
        return ["not_deployed"]
    if state not in {"DEPLOYED_DISABLED", "DEPLOYED_ENABLED"}:
        return ["deployment_state_unrecognized"]
    missing = [f"required:{key}" for key in CLOUD_TASK_FIELDS if not _present(checks.get(key))]
    if missing:
        return missing
    if str(checks.get("user_or_service_account")) in {"root", "0"}:
        return ["task_must_not_run_as_root"]
    if state == "DEPLOYED_DISABLED" and checks.get("enabled") is not False:
        return ["disabled_deployment_must_be_enabled_false"]
    if state == "DEPLOYED_ENABLED":
        if checks.get("enabled") is not True or checks.get("last_run_result") != 0:
            return ["enabled_deployment_requires_a_completed_run"]
        if not all(checks.get(key) is True for key in ("independent_grant", "persistent_storage", "formal_approval")):
            return ["enabled_task_missing_grant_storage_or_approval"]
    return []


def cloud_environment_issues(checks):
    if checks.get("environment_class") != "PERSISTENT_LINUX_HOST":
        return ["ephemeral_agent_is_not_production"]
    required = ("systemd_timers", "persistent_data_volume", "clock_synchronized", "separate_service_accounts")
    if not all(checks.get(key) is True for key in required):
        return ["cloud_environment_incomplete"]
    return []


def review_cloud(doc, *, candidate, observation, evidence_root, now):
    """Cloud candidate gate. It never promotes a record and never accepts this agent VM as production."""
    now = now or datetime.now(timezone.utc)
    structural = []
    if doc.get("target_commit") != candidate or doc.get("windows_tasks") != "NOT_APPLICABLE":
        structural.append("commit_target_mismatch" if doc.get("target_commit") != candidate else "windows_tasks_must_be_not_applicable")
    if observation and not observation.get("error"):
        if observation.get("commit") != doc.get("target_commit"):
            structural.append("commit_target_mismatch")
        if observation.get("protocol_sha256") and observation.get("protocol_sha256") != doc.get("phase2_protocol_sha256"):
            structural.append("protocol_hash_mismatch")
        if observation.get("production_tree_unchanged") is False:
            structural.append("production_baseline_drift")
    elif observation and observation.get("error"):
        structural.append(observation["error"])
    launch = {"SOURCE-01", "TRANSFER-01", "APPROVAL-01", "GATE-01", *CLOUD_GATES, *CLOUD_TASKS,
              *(f"TASK-{role.upper()}" for role in ROLES), OPERATIONAL_SECURITY}
    items = []
    for row in doc.get("records") or []:
        requirement = row.get("requirement_id")
        state = row.get("status")
        issues = []
        if requirement in {f"WIN-{role.upper()}" for role in ROLES} | {"STORAGE-01", "HTFT-01", "BACKUP-01"}:
            if state != "NOT_APPLICABLE":
                issues.append("windows_requirement_not_applicable")
            items.append({"requirement_id": requirement, "status": "NOT_APPLICABLE" if not issues else "REJECTED",
                          "accepted": not issues, "formal_acceptance": False, "issues": issues,
                          "blocks_launch": bool(issues)})
            continue
        if requirement == CODE_ISOLATION:
            passed = state == "CODE_PASS" and not structural
            items.append({"requirement_id": requirement, "status": "CODE_PASS" if passed else "REJECTED",
                          "code_result": "PASS" if passed else "FAIL", "formal_acceptance": False,
                          "accepted": False, "issues": [] if passed else ["code_isolation_not_recorded"],
                          "blocks_launch": not passed})
            continue
        if state == "NOT_DEPLOYED":
            issues = ["not_deployed"]
        elif state != "VERIFIED":
            issues = [f"evidence_{str(state).lower()}"]
        else:
            issues = ["protected_attestation_or_attachment_missing_invalid"]
            if evidence_root is not None and row.get("evidence_path"):
                try:
                    payload = _load(_bounded_read(_restricted_path(evidence_root, row["evidence_path"])))
                    checks = payload.get("checks") or {}
                    if requirement == "CLOUD-01":
                        issues = cloud_environment_issues(checks)
                    elif requirement in CLOUD_TASKS:
                        issues = cloud_task_issues(checks)
                    else:
                        issues = [] if checks else ["field_or_evidence_check_failed"]
                except (OSError, ValueError, KeyError, TypeError):
                    issues = ["protected_attestation_or_attachment_missing_invalid"]
        blocks = requirement in launch
        items.append({"requirement_id": requirement, "owner": row.get("owner"), "status": state if state != "VERIFIED" or not issues else "REJECTED",
                      "accepted": not issues, "formal_acceptance": bool(requirement in CLOUD_TASKS and state == "VERIFIED" and not issues and "not_deployed" not in issues),
                      "issues": issues, "blocks_launch": blocks and bool(issues)})
    blocked = bool(structural or any(item["blocks_launch"] for item in items))
    return {"status": "BLOCKED" if blocked else "READY", "read_only": True, "deployment": "cloud-linux",
            "issues": structural, "requirements": items}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, prog="v050_rc.py preflight")
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="directory with register.json")
    parser.add_argument("--register", type=Path, help="candidate register file; read-only, not the historical pack")
    parser.add_argument("--evidence-root", type=Path, help="explicit approved restricted evidence copy")
    parser.add_argument("--trusted-register-sha256", help="independently approved digest, not a local rehash")
    parser.add_argument("--candidate-commit", default=None, help="explicit future candidate, if separately reviewed")
    args = parser.parse_args(argv)
    if args.register:
        observation = None
        candidate = args.candidate_commit
        try:
            header = _load(_bounded_read(args.register))
            target = header.get("target_commit")
            if candidate is None:
                candidate = target
            baseline = header.get("production_baseline")
            if _hex(target, COMMIT) and _hex(baseline, COMMIT):
                observation = observe_commit(target, baseline)
        except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
            observation = {"error": "commit_unreadable"}
        result = review(register_path=args.register, evidence_root=args.evidence_root,
                        trusted_sha=args.trusted_register_sha256, candidate=candidate or FROZEN,
                        observation=observation)
    else:
        result = review(args.pack, evidence_root=args.evidence_root, trusted_sha=args.trusted_register_sha256,
                        candidate=args.candidate_commit or FROZEN)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "READY" else 2
