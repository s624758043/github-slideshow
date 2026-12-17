import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import v050_rc_preflight as check

FUTURE = "a" * 40  # hypothetical candidate for exercising validators, not a release
NOW = check._instant("2026-03-01T00:00:00Z")
COLLECTED = "2026-01-03T02:10:00Z"
APPROVED = "2026-01-03T03:00:00Z"
EFFECTIVE = "2026-01-03T04:00:00Z"
TRANSFER = "2026-01-04T05:00:00Z"
EXPIRY = "2026-07-01T00:00:00Z"


def _bytes(value):
    return json.dumps(value, sort_keys=True).encode()


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _item(out, key):
    return next(row for row in out["requirements"] if row["requirement_id"] == key)


def _make_dossier(tmp_path, *, candidate=FUTURE, changes=None, absent=None):
    """Local validation metadata fixtures, never official/operational records."""
    root = tmp_path / "restricted"
    root.mkdir(exist_ok=True)
    pack = tmp_path / "pack"
    pack.mkdir(exist_ok=True)
    raw = b"fixture to test hashing only"
    blob = root / "attached.bin"
    blob.write_bytes(raw)
    digest = _sha(raw)
    attestation = {
        "SOURCE-01": ("official_schedule regulation_completion version_receipt raw data_rights source_approval", dict(
            country="FixtureCountry", league_id="league", source_name="official-fixture",
            official_url="https://example.invalid/", official_match_id="m01", season_id="s01",
            home_team_id="a", away_team_id="b", kickoff_at="2026-01-03T00:00:00Z",
            match_timezone="Asia/Tokyo", schedule_observed_at="2026-01-02T15:00:00Z",
            completed_at_90="2026-01-03T02:00:00Z", result_available_at="2026-01-03T02:05:00Z",
            captured_at=COLLECTED, raw_sha256=digest, qualification_approver="review-role",
            approved_at=APPROVED, effective_at=EFFECTIVE, origin="official_live_capture")),
        "STORAGE-01": ("registration acl_export positive_acl_log negative_acl_log", dict(
            filesystem="NTFS", storage_id="fixture-vault", owner="role",
            paths=dict(storage=r"C:\vault", raw_evidence=r"C:\vault\sources", predictions=r"C:\vault\preds",
                       settlements=r"C:\vault\actuals", htft=r"C:\vault\private", landing=r"C:\landing", trust=r"C:\trust"),
            least_privilege=True, negative_acl=True)),
        "HTFT-01": ("implementation_review positive_acl_log negative_acl_log seal_inspection restore_acl_log", dict(
            implementation_commit=candidate, private_path=r"C:\vault\private", private_index=r"C:\vault\private\index",
            writer_sid="S-1-5-21-555", evaluator_sid="S-1-5-21-5556",
            negative_tests=dict.fromkeys(check.HTFT_NEGATIVE_ROLES, "ACCESS_DENIED"),
            ordinary_seals_exclude_nine_grid=True, isolated_restore_verified=True)),
        "TRANSFER-01": ("raw independent_receipt replay_log rejection_log gap_log", dict(
            source_qualification_evidence_id="EV-SOURCE-01", country="FixtureCountry", league_id="league",
            source_name="official-fixture", original_sha256=digest, sender_sha256=digest,
            received_sha256=digest, capture_at=TRANSFER, received_at=TRANSFER, sender_owner="sender",
            receiver_owner="receiver", hash_issuer="independent", replay="NO_DUPLICATE",
            rejection_recorded=True, gap_recorded=True, health_hours=check.HEALTH)),
        "BACKUP-01": ("backup_manifest restore_log restore_acl_log", dict(
            backup_id="fixture-backup", backup_completed_at=TRANSFER, restore_completed_at=TRANSFER,
            backup_objects=["protocol", "qualifications", "receipts", "state", "predictions", "seals",
                            "reports", "private_htft"],
            isolated_restore=True, hashes_match=True, no_recompute_or_reopen=True)),
        "APPROVAL-01": ("explicit_user_approval private_htft_approval registration_approval", dict(
            candidate=candidate, owner_approval=True, htft_storage_approval=True, registration_approval=True)),
        "GATE-01": ("final_review freeze_review", dict(
            candidate=candidate, decision="READY", protocol_unchanged=True, explicit_handoff_only=True)),
    }
    for i, role in enumerate(check.ROLES):
        task = f"shadow-fixture-{role}"
        sid = f"S-1-5-21-{100+i}"
        key = role.upper()
        attestation[f"WIN-{key}"] = ("task_definition runtime_inventory execution_rights", dict(
            deployment_state="DEPLOYED", task_name=task, task_path="\\" + task, sid=sid,
            logon_type="S4U", run_level="LeastPrivilege", executable=r"C:\fixture\python.exe",
            arguments=[r"C:\fixture\v050_rc_phase2.py", "run-task", "--registration", r"C:\fixture\registration.json",
                       "--task", role], working_directory=r"C:\fixture", python_version="fixture-python",
            dependencies={"numpy": "fixture-version"}, tzdata_version="fixture-tzdata",
            execution_rights="VERIFIED_LEAST_PRIVILEGE", log_path=r"C:\fixture\log",
            last_run_result="NEVER_RUN", enabled=False))
        attestation[f"TASK-{key}"] = ("task_grant", dict(
            role=role, sid=sid, task_path="\\" + task, approved_by="grant-role",
            effective_at=EFFECTIVE, valid_until=EXPIRY))
    records = []
    for requirement, (attachments, values) in attestation.items():
        if absent == requirement:
            continue
        evidence_id = f"EV-{requirement}"
        entry = {
            "schema": "rc050-go-live-attestation-v1", "candidate": candidate,
            "classification": "formal_operational", "evidence_id": evidence_id, "requirement_id": requirement,
            "attachments": {name: {"path": "attached.bin", "sha256": digest} for name in attachments.split()},
            "checks": values,
        }
        if changes:
            changes(requirement, entry)
        path = root / f"{requirement}.json"
        path.write_bytes(_bytes(entry))
        records.append(dict(evidence_id=evidence_id, requirement_id=requirement, owner="owner",
                            evidence_path=path.name, sha256=_sha(path.read_bytes()), verified_at=TRANSFER,
                            status="VERIFIED", reviewer="reviewer", notes=None))
    register = _bytes(dict(schema="rc050-go-live-register-v1", target_commit=candidate, records=records))
    (pack / "register.json").write_bytes(register)
    return pack, root, _sha(register)


def test_missing_pack_is_blocked_without_creating_any_files(tmp_path):
    cmd = Path(check.__file__).with_name("v050_rc.py")
    env = {**os.environ, "FOOTBALL_RC050_ENABLED": "1", "PYTHONPATH": str(tmp_path / "nonexistent")}
    called = subprocess.run([sys.executable, "-S", str(cmd), "preflight", "--pack", str(tmp_path / "missing")],
                            cwd=tmp_path, env=env, capture_output=True, text=True)
    assert called.returncode == 2 and not called.stderr
    result = json.loads(called.stdout)
    assert result["status"] == "BLOCKED" and result["read_only"]
    assert len(result["requirements"]) == 19
    assert not list(tmp_path.iterdir())


def test_complete_independently_pinned_hypothetical_dossier_only_qualifies_as_a_report(tmp_path):
    pack, root, trusted = _make_dossier(tmp_path)
    files = {path: path.read_bytes() for path in tmp_path.glob("*/*")}
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert out["status"] == "READY"
    assert all(row["accepted"] and row["status"] == "VERIFIED" for row in out["requirements"])
    assert {path: path.read_bytes() for path in tmp_path.glob("*/*")} == files
    assert "S-1-5-" not in json.dumps(out) and str(root) not in json.dumps(out)


def test_existing_evidence_does_not_pass_without_independent_digest(tmp_path):
    pack, root, _ = _make_dossier(tmp_path)
    out = check.review(pack, evidence_root=root, candidate=FUTURE, now=NOW)
    assert out["status"] == "BLOCKED"
    assert _item(out, "SOURCE-01")["status"] == "REJECTED"
    assert "independent_register_sha256_required" in _item(out, "SOURCE-01")["issues"]


def test_source_fields_and_legacy_classification_cannot_be_filled_by_presence(tmp_path):
    def changes(requirement, entry):
        if requirement == "SOURCE-01":
            del entry["checks"]["completed_at_90"]
            del entry["checks"]["official_match_id"]
    pack, root, trusted = _make_dossier(tmp_path, changes=changes)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert _item(out, "SOURCE-01")["issues"] == ["required:official_match_id", "required:completed_at_90"]
    assert out["status"] == "BLOCKED"

    def legacy(requirement, entry):
        if requirement == "SOURCE-01":
            entry["checks"]["origin"] = "legacy_unverified_provenance"
    pack, root, trusted = _make_dossier(tmp_path, changes=legacy)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert _item(out, "SOURCE-01")["status"] == "REJECTED"


def test_template_cannot_stand_in_for_deployed_task_or_task_grant(tmp_path):
    def not_deployed(requirement, entry):
        if requirement == "WIN-PREDICT":
            entry["checks"]["deployment_state"] = "NOT_DEPLOYED"
    pack, root, trusted = _make_dossier(tmp_path, changes=not_deployed)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert _item(out, "WIN-PREDICT")["issues"] == ["not_deployed"]
    assert _item(out, "TASK-PREDICT")["issues"] == ["task_grant_does_not_match_deployed_identity"]


def test_frozen_candidate_stays_blocked_and_no_relabeling(tmp_path):
    pack, root, trusted = _make_dossier(tmp_path, candidate=check.FROZEN)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, now=NOW)
    assert out["status"] == "BLOCKED"
    assert "frozen_commit_shares_private_htft_payload_and_seals" in _item(out, "HTFT-01")["issues"]
    assert not _item(out, "HTFT-01")["accepted"]


def test_htft_requires_negative_access_and_separate_writer_and_evaluator(tmp_path):
    def unsafe(requirement, entry):
        if requirement == "HTFT-01":
            entry["checks"]["negative_tests"]["quality"] = "ACCESS_GRANTED"
            entry["checks"]["evaluator_sid"] = entry["checks"]["writer_sid"]
    pack, root, trusted = _make_dossier(tmp_path, changes=unsafe)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert _item(out, "HTFT-01")["status"] == "REJECTED"
    assert out["status"] == "BLOCKED"


def test_pending_uploaded_evidence_is_never_promoted(tmp_path):
    pack, root, _ = _make_dossier(tmp_path)
    register = pack / "register.json"
    data = json.loads(register.read_bytes())
    row = next(item for item in data["records"] if item["requirement_id"] == "SOURCE-01")
    row["status"] = "PENDING"
    register.write_bytes(_bytes(data))
    out = check.review(pack, evidence_root=root, trusted_sha=_sha(register.read_bytes()),
                       candidate=FUTURE, now=NOW)
    assert _item(out, "SOURCE-01")["status"] == "PENDING"
    assert out["status"] == "BLOCKED"
    assert next(item for item in json.loads(register.read_bytes())["records"]
                if item["requirement_id"] == "SOURCE-01")["status"] == "PENDING"


@pytest.mark.parametrize("kind", ["changed", "symlink"])
def test_bad_protected_attachment_is_rejected_without_printing_path(tmp_path, kind):
    pack, root, trusted = _make_dossier(tmp_path)
    attached = root / "attached.bin"
    if kind == "changed":
        attached.write_bytes(b"bad")
    else:
        external = tmp_path / "external"
        external.write_bytes(attached.read_bytes())
        attached.unlink()
        attached.symlink_to(external)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert out["status"] == "BLOCKED"
    assert _item(out, "SOURCE-01")["issues"] == ["protected_attestation_or_attachment_missing_invalid"]
    assert str(tmp_path) not in json.dumps(out)
