from pathlib import Path

import pytest

from app.application import rc050_cloud_host as host
from scripts import v050_rc_preflight as check

UNIT = Path(__file__).resolve().parents[2] / "scripts/linux/rc050-cloud"


def test_agent_container_is_not_a_production_host():
    result = host.classify({"pid1": "tini", "systemd_running": False, "persistent_data_volume": False,
                            "clock_synchronized": False})
    assert result["environment_class"] == "EPHEMERAL_AGENT"
    assert result["formal_production"] is False
    with pytest.raises(RuntimeError, match="EPHEMERAL_AGENT_IS_NOT_PRODUCTION_STORAGE"):
        host.assert_production_layout("/srv/football-rc050", host.live_facts() | {
            "pid1": "tini", "systemd_running": False, "persistent_data_volume": False,
            "clock_synchronized": False})


def test_temporary_directory_cannot_be_formal_storage():
    facts = {"pid1": "systemd", "systemd_running": True, "persistent_data_volume": True,
             "clock_synchronized": True}
    with pytest.raises(RuntimeError, match="TEMPORARY_DIRECTORY"):
        host.assert_production_layout("/tmp/football-rc050", facts)


def test_task_templates_are_separate_and_disabled():
    service = (UNIT / "football-rc050@.service").read_text()
    assert "User=football-%i" in service
    assert not any(line.startswith("Environment=FOOTBALL_RC050_ENABLED=1") for line in service.splitlines())
    schedules = (UNIT / "schedules.conf").read_text()
    for role in host.ROLES:
        assert f"{role}=" in schedules
    assert host.HEALTH_HOURS == {"fixtures": 36, "predict": 3, "results": 36, "quality": 6,
                                 "evaluate": 36, "sync": 6}


def _cloud_register():
    rows = []
    for requirement in ("SOURCE-01", "TRANSFER-01", "APPROVAL-01", "GATE-01", *check.CLOUD_GATES,
                        *check.CLOUD_TASKS, *(f"TASK-{role.upper()}" for role in check.ROLES)):
        rows.append({"evidence_id": f"EV-{requirement}", "requirement_id": requirement, "owner": "owner",
                     "evidence_path": None, "sha256": None, "verified_at": None, "status": "MISSING",
                     "reviewer": None, "notes": "waiting"})
    for requirement in ("WIN-FIXTURES", "STORAGE-01", "HTFT-01", "BACKUP-01"):
        rows.append({"evidence_id": f"EV-{requirement}", "requirement_id": requirement, "owner": "owner",
                     "evidence_path": None, "sha256": None, "verified_at": None, "status": "NOT_APPLICABLE",
                     "reviewer": None, "notes": "replaced by cloud evidence"})
    rows.append({"evidence_id": "EV-HTFT-CODE-ISOLATION", "requirement_id": "HTFT-CODE-ISOLATION",
                 "owner": "owner", "evidence_path": None, "sha256": None, "verified_at": None,
                 "status": "CODE_PASS", "reviewer": None, "notes": "code only"})
    rows.append({"evidence_id": "EV-HTFT-OPERATIONAL-SECURITY", "requirement_id": "HTFT-OPERATIONAL-SECURITY",
                 "owner": "owner", "evidence_path": None, "sha256": None, "verified_at": None,
                 "status": "PENDING", "reviewer": None, "notes": "awaiting approval"})
    return {"schema": "rc050-cloud-candidate-gate-v1", "target_commit": "b" * 40,
            "production_baseline": "58dc23b89dde970eada230206dd874e23c19b6e5",
            "phase2_protocol_sha256": "c" * 64, "windows_tasks": "NOT_APPLICABLE", "records": rows}


def test_cloud_gate_stays_blocked_and_windows_evidence_does_not_count(tmp_path):
    path = tmp_path / "register.json"
    import json
    path.write_text(json.dumps(_cloud_register()))
    before = path.read_bytes()
    out = check.review(register_path=path, candidate="b" * 40, now=check._instant("2026-03-01T00:00:00Z"))
    assert path.read_bytes() == before
    def item(key):
        return next(row for row in out["requirements"] if row["requirement_id"] == key)

    assert out["status"] == "BLOCKED" and out["deployment"] == "cloud-linux"
    assert item("WIN-FIXTURES")["status"] == "NOT_APPLICABLE"
    assert item("HTFT-CODE-ISOLATION")["formal_acceptance"] is False
    assert item("CLOUD-01")["issues"] == ["evidence_missing"]


def test_not_deployed_cloud_task_does_not_invent_an_identity():
    assert check.cloud_task_issues({"deployment_state": "NOT_DEPLOYED"}) == ["not_deployed"]
    disabled = {key: "value" for key in check.CLOUD_TASK_FIELDS}
    disabled.update(deployment_state="DEPLOYED_DISABLED", enabled=False, user_or_service_account="football-predict",
                    dependencies={"numpy": "1.26.4"}, arguments=["run-task", "--task", "predict"],
                    last_run_result="NEVER_RUN")
    assert check.cloud_task_issues(disabled) == []
    disabled["user_or_service_account"] = "root"
    assert check.cloud_task_issues(disabled) == ["task_must_not_run_as_root"]


def test_ephemeral_environment_cannot_pass_cloud_01():
    assert check.cloud_environment_issues({"environment_class": "EPHEMERAL_AGENT"}) == [
        "ephemeral_agent_is_not_production"]
