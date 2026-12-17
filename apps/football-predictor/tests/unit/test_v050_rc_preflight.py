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
            deployment_state="DEPLOYED_DISABLED", task_name=task, task_path="\\" + task, sid=sid,
            logon_type="S4U", run_level="LeastPrivilege", executable=r"C:\fixture\python.exe",
            arguments=[r"C:\fixture\v050_rc_phase2.py", "run-task", "--registration", r"C:\fixture\registration.json",
                       "--task", role], working_directory=r"C:\fixture", python_version="fixture-python",
            dependencies={"numpy": "fixture-version"}, tzdata_version="fixture-tzdata",
            execution_rights="VERIFIED_LEAST_PRIVILEGE", log_path=r"C:\fixture\log",
            last_run_result="NEVER_RUN", enabled=False))
        attestation[f"TASK-{key}"] = ("task_grant", dict(
            role=role, purpose=f"authorize the {role} leaf", scope="named source and task only",
            sid=sid, task_path="\\" + task, approved_by="grant-role",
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
    assert _item(out, "WIN-PREDICT")["formal_acceptance"] is False
    assert _item(out, "TASK-PREDICT")["issues"] == []
    assert _item(out, "TASK-PREDICT")["accepted"] is True
    assert out["status"] == "BLOCKED"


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


CANDIDATE = "1f7af4e794ec70c06c32ea0025f8651d087009a6"
PARENT = "bf707c17816c600b59143617368cd3d24e29d026"
PROTOCOL = "69370e595bcebaa4ed35e3a8ef8f416cf4a093ef9b37ceaecc3585538dd91cb7"
PRODUCTION = "58dc23b89dde970eada230206dd874e23c19b6e5"
CODE = "443f637c2151a9cd6e71402c0fc1f72f3c67d9521392316bcbbb1769164ba362"


def _observation():
    return {"commit": CANDIDATE, "parent": PARENT, "protocol_sha256": PROTOCOL,
            "production_baseline": PRODUCTION, "production_tree_unchanged": True, "code_sha256": CODE}


def _candidate_register(tmp_path, **changes):
    records = [dict(evidence_id=f"EV-{req}", requirement_id=req, owner="owner", evidence_path=None,
                    sha256=None, verified_at=None, status="MISSING", reviewer=None, notes="open")
               for req in check.REQUIREMENTS]
    records.append(dict(evidence_id="EV-HTFT-CODE-ISOLATION", requirement_id="HTFT-CODE-ISOLATION",
                        owner="owner", evidence_path=None, sha256=None, verified_at=None,
                        status="CODE_PASS", reviewer=None, notes="code only"))
    records.append(dict(evidence_id="EV-HTFT-OPERATIONAL-SECURITY", requirement_id="HTFT-OPERATIONAL-SECURITY",
                        owner="owner", evidence_path=None, sha256=None, verified_at=None,
                        status="PENDING", reviewer=None, notes="not deployed"))
    doc = {"schema": "rc050-candidate-gate-register-v1", "target_commit": CANDIDATE, "parent_commit": PARENT,
           "phase2_protocol_sha256": PROTOCOL, "production_baseline": PRODUCTION, "code_sha256": CODE,
           "formal_launch_requirements": list(check.REQUIREMENTS), "records": records}
    doc.update(changes)
    path = tmp_path / "candidate-register.json"
    path.write_bytes(_bytes(doc))
    return path


def test_candidate_register_records_code_result_without_becoming_ready(tmp_path):
    path = _candidate_register(tmp_path)
    before = path.read_bytes()
    out = check.review(register_path=path, candidate=CANDIDATE, observation=_observation(), now=NOW)
    assert path.read_bytes() == before
    assert out["status"] == "BLOCKED" and out["read_only"]
    assert _item(out, "HTFT-CODE-ISOLATION")["code_result"] == "PASS"
    assert _item(out, "HTFT-CODE-ISOLATION")["formal_acceptance"] is False
    assert _item(out, "HTFT-OPERATIONAL-SECURITY")["status"] == "PENDING"
    assert _item(out, "HTFT-01")["issues"] == ["evidence_missing"]
    assert "frozen_commit_shares_private_htft_payload_and_seals" not in json.dumps(out)
    assert all(row["status"] != "VERIFIED" for row in out["requirements"])


def test_candidate_commit_mismatch_stays_blocked_and_does_not_write(tmp_path):
    path = _candidate_register(tmp_path)
    before = path.read_bytes()
    out = check.review(register_path=path, candidate=FUTURE, observation=_observation(), now=NOW)
    assert path.read_bytes() == before
    assert out["status"] == "BLOCKED"
    assert "commit_target_mismatch" in out["issues"]
    assert _item(out, "HTFT-CODE-ISOLATION")["code_result"] == "FAIL"
    assert "frozen_commit_shares_private_htft_payload_and_seals" not in json.dumps(out)


def test_preflight_register_command_is_read_only(tmp_path, monkeypatch, capsys):
    path = _candidate_register(tmp_path)
    before = path.read_bytes()
    monkeypatch.setattr(check, "observe_commit", lambda rev, baseline: _observation())
    assert check.main(["--register", str(path)]) == 2
    assert path.read_bytes() == before
    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "BLOCKED"
    assert _item(printed, "SOURCE-01")["status"] == "MISSING"
    assert _item(printed, "STORAGE-01")["status"] == "MISSING"
    assert _item(printed, "BACKUP-01")["status"] == "MISSING"


def test_observed_candidate_commit_matches_its_register_pin():
    observed = check.observe_commit(CANDIDATE, PRODUCTION)
    assert observed == _observation()


def test_not_deployed_records_absence_without_inventing_runtime_identity(tmp_path):
    def bare(requirement, entry):
        if requirement == "WIN-SYNC":
            entry["checks"] = {"deployment_state": "NOT_DEPLOYED"}
            entry["attachments"] = {}
    pack, root, trusted = _make_dossier(tmp_path, changes=bare)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    row = _item(out, "WIN-SYNC")
    assert row["issues"] == ["not_deployed"]
    assert row["required_fields"] == ["deployment_state"]
    assert row["accepted"] is False and row["formal_acceptance"] is False
    assert "sid" not in row["issues"]
    assert _item(out, "TASK-SYNC")["accepted"] is True
    assert out["status"] == "BLOCKED"


def test_disabled_deployment_requires_real_identity_and_does_not_approve_the_grant(tmp_path):
    def drop_sid(requirement, entry):
        if requirement == "WIN-FIXTURES":
            del entry["checks"]["sid"]
    pack, root, trusted = _make_dossier(tmp_path, changes=drop_sid)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert "required:sid" in _item(out, "WIN-FIXTURES")["issues"]
    assert _item(out, "WIN-FIXTURES")["formal_acceptance"] is False
    assert _item(out, "TASK-FIXTURES")["accepted"] is True
    assert out["status"] == "BLOCKED"

    def enabled(requirement, entry):
        if requirement == "WIN-QUALITY":
            entry["checks"]["enabled"] = True
    pack, root, trusted = _make_dossier(tmp_path, changes=enabled)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert _item(out, "WIN-QUALITY")["issues"] == ["field_or_evidence_check_failed"]
    assert _item(out, "TASK-QUALITY")["accepted"] is True


def test_enabled_task_needs_independent_grant_storage_and_approval(tmp_path):
    def enable(requirement, entry):
        if requirement == "WIN-RESULTS":
            entry["checks"]["deployment_state"] = "DEPLOYED_ENABLED"
            entry["checks"]["enabled"] = True
            entry["checks"]["last_run_result"] = 0
    pack, root, trusted = _make_dossier(tmp_path, changes=enable)
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert _item(out, "WIN-RESULTS")["accepted"] is True
    assert _item(out, "WIN-RESULTS")["formal_acceptance"] is True
    assert out["status"] == "READY"

    pack, root, trusted = _make_dossier(tmp_path, changes=enable, absent="APPROVAL-01")
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert _item(out, "WIN-RESULTS")["issues"] == ["enabled_task_missing_independent_grant_storage_or_approval"]
    assert _item(out, "WIN-RESULTS")["formal_acceptance"] is False
    assert _item(out, "TASK-RESULTS")["accepted"] is True
    assert _item(out, "WIN-FIXTURES")["accepted"] is True
    assert out["status"] == "BLOCKED"

    pack, root, trusted = _make_dossier(tmp_path, changes=enable, absent="STORAGE-01")
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert "enabled_task_missing_independent_grant_storage_or_approval" in _item(out, "WIN-RESULTS")["issues"]
    assert out["status"] == "BLOCKED"

    pack, root, trusted = _make_dossier(tmp_path, changes=enable, absent="TASK-RESULTS")
    out = check.review(pack, evidence_root=root, trusted_sha=trusted, candidate=FUTURE, now=NOW)
    assert "enabled_task_missing_independent_grant_storage_or_approval" in _item(out, "WIN-RESULTS")["issues"]
    assert _item(out, "TASK-RESULTS")["status"] == "MISSING"
    assert out["status"] == "BLOCKED"
