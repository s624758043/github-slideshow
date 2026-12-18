"""0.5.1 stays behind its own switch and does not replace 0.4.4."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.application.predict import DEFAULT_MODEL_VERSION
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]


def _client(tmp_path: Path, *, enabled: bool):
    engine = get_engine(f"sqlite:///{tmp_path / 't.db'}")
    init_db(engine)
    app = create_app(
        session_factory=get_session_factory(engine),
        rc051_enabled=enabled,
        rc051_store_path=str(tmp_path / "rc051.json"),
    )
    return TestClient(app), app


def _license(client: TestClient, source_id: str = "synth") -> None:
    client.post(
        "/api/v051/sources",
        json={
            "source_id": source_id,
            "source_name": source_id,
            "endpoint": "synthetic://local",
            "owner": "synthetic-owner",
            "license_name": "internal-synthetic",
            "license_evidence": "synthetic evidence",
            "license_version": "0",
            "allow_auto_collect": True,
            "allow_persist": True,
            "allow_training": True,
            "allow_commercial": False,
            "allow_redistribute": False,
        },
    )
    client.post(
        f"/api/v051/sources/{source_id}/license",
        json={
            "reviewer": "reviewer",
            "reviewed_at": "2026-01-01T00:00:00+00:00",
            "effective_at": "2026-01-02T00:00:00+00:00",
        },
    )
    client.post(
        f"/api/v051/sources/{source_id}/time-evidence",
        json={"reviewer": "reviewer", "reviewed_at": "2026-01-03T00:00:00+00:00"},
    )


def test_switch_off_leaves_044_in_place(tmp_path: Path):
    client, app = _client(tmp_path, enabled=False)
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["model_version"] == "poisson-dc-0.4.4"
    assert DEFAULT_MODEL_VERSION == "poisson-dc-0.4.4"
    paths = {route.path for route in app.routes}
    assert "/api/predict/{match_id}" in paths
    assert "/api/v051/freeze" in paths
    status = client.get("/api/v051/status")
    assert status.json()["enabled"] is False
    assert status.json()["replaces_044"] is False
    assert status.json()["real_collection"] is False
    refused = client.post("/api/v051/freeze", json={})
    assert refused.status_code == 404
    assert refused.json()["prediction_status"] == "NO_PREDICTION"
    assert refused.json()["probabilities"] is None


def test_api_refuses_unapproved_real_and_naive_inputs(tmp_path: Path, caplog):
    client, _app = _client(tmp_path, enabled=True)
    caplog.set_level("INFO", logger="football.rc051")
    pending = client.post(
        "/api/v051/sources/jingcai/approve",
        json={"approver": "owner", "approved_at": "2026-01-04T00:00:00+00:00", "owner_approval": True},
    )
    assert pending.status_code == 409
    assert pending.json()["prediction_status"] == "SOURCE_NOT_APPROVED"
    _license(client)
    denied = client.post(
        "/api/v051/sources/synth/approve",
        json={"approver": "owner", "approved_at": "2026-01-04T00:00:00+00:00", "owner_approval": False},
    )
    assert denied.status_code == 409
    approved = client.post(
        "/api/v051/sources/synth/approve",
        json={"approver": "owner", "approved_at": "2026-01-04T00:00:00+00:00", "owner_approval": True},
    )
    assert approved.json()["status"] == "SOURCE_APPROVED"
    assert approved.json()["real_collection"] is False
    real = client.post(
        "/api/v051/snapshots",
        json={
            "source_id": "synth",
            "source_match_id": "h0",
            "resource": "synthetic://h0",
            "raw": {"id": "h0"},
            "captured_at": "2026-01-01T21:00:00+00:00",
            "parser_version": "synthetic-1",
            "parsed": {"source_match_id": "h0"},
            "dataset_kind": "REAL",
        },
    )
    assert real.status_code == 409
    assert real.json()["prediction_status"] == "REAL_COLLECTION_CLOSED"
    naive = client.post(
        "/api/v051/snapshots",
        json={
            "source_id": "synth",
            "source_match_id": "h0",
            "resource": "synthetic://h0",
            "raw": {"id": "h0"},
            "captured_at": "2026-01-01T21:00:00",
            "parser_version": "synthetic-1",
            "parsed": {"source_match_id": "h0", "ft_home": 1, "ft_away": 0},
            "dataset_kind": "SYNTHETIC_ONLY",
        },
    )
    assert naive.status_code == 409
    assert naive.json()["prediction_status"] == "NAIVE_TIME"
    assert naive.json()["probabilities"] is None
    assert any("rc051 refused" in rec.message for rec in caplog.records)


def test_store_survives_a_new_app_and_044_process_can_restart(tmp_path: Path):
    client, _app = _client(tmp_path, enabled=True)
    _license(client)
    client.post(
        "/api/v051/sources/synth/approve",
        json={"approver": "owner", "approved_at": "2026-01-04T00:00:00+00:00", "owner_approval": True},
    )
    captured = client.post(
        "/api/v051/snapshots",
        json={
            "source_id": "synth",
            "source_match_id": "h0",
            "resource": "synthetic://h0",
            "raw": {"id": "h0"},
            "captured_at": "2026-01-01T21:00:00+00:00",
            "parser_version": "synthetic-1",
            "parsed": {
                "competition_id": "SYN",
                "season_id": "2025/26",
                "source_match_id": "h0",
                "home_team_id": "t1",
                "away_team_id": "t2",
                "match_date": "2026-01-01",
                "ft_home": 1,
                "ft_away": 0,
                "completed_at": "2026-01-01T20:00:00+00:00",
            },
            "dataset_kind": "SYNTHETIC_ONLY",
        },
    )
    assert captured.status_code == 200
    again, _app2 = _client(tmp_path, enabled=True)
    assert again.app.state.rc051_store.sources["synth"].status == "SOURCE_APPROVED"
    assert len(again.app.state.rc051_store.snapshots) == 1
    _restart_044(tmp_path)


def _restart_044(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "backend")
    env["FP_DATABASE_URL"] = f"sqlite:///{tmp_path / 'restart.db'}"
    env["FP_RC051_ENABLED"] = "0"
    port = "8765"
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        port,
    ]
    for _attempt in range(2):
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.time() + 20
            seen = False
            while time.time() < deadline:
                if process.poll() is not None:
                    break
                try:
                    from urllib.request import urlopen

                    with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
                        body = response.read().decode()
                    assert "poisson-dc-0.4.4" in body
                    seen = True
                    break
                except Exception:
                    time.sleep(0.3)
            assert seen, "0.4.4 health did not answer"
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
