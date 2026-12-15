"""HTTP API smoke tests for M1."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.infrastructure.db import get_engine, get_session_factory, init_db


@pytest.fixture()
def client(tmp_path: Path):
    engine = get_engine(f"sqlite:///{tmp_path / 't.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    app = create_app(session_factory=factory)
    with TestClient(app) as c:
        yield c


def test_health(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["milestone"] == "UI"
    assert body["model_version"] == "poisson-dc-0.4.3"


def test_import_and_quality(client: TestClient, fixtures_complete: Path) -> None:
    r = client.post("/api/import/bundle", json={"path": str(fixtures_complete), "sandbox": True})
    assert r.status_code == 200
    body = r.json()
    assert body["sandbox"] is True
    assert body["force_tier"] == "simulated"

    q = client.get("/api/data-quality")
    assert q.status_code == 200
    assert q.json()["match_count"] >= 1

    matches = client.get("/api/matches", params={"include_simulated": True})
    assert matches.status_code == 200
    mid = matches.json()[0]["id"]
    # find demo_001
    for row in matches.json():
        if row["external_match_key"] == "demo_001":
            mid = row["id"]
            break

    comp = client.get(f"/api/matches/{mid}/completeness")
    assert comp.status_code == 200

    emit = client.post(
        "/api/analysis/conclusions",
        json={"match_id": mid, "sandbox": False},
    )
    assert emit.status_code == 409
    assert emit.json()["detail"]["code"] == "SIMULATED_DATA_BLOCKED"


def test_bootstrap_sandbox_idempotent_and_export(client: TestClient) -> None:
    a = client.post("/api/bootstrap/sandbox")
    b = client.post("/api/bootstrap/sandbox")
    assert a.status_code == 200 and b.status_code == 200
    matches = client.get("/api/matches", params={"include_simulated": True})
    assert matches.status_code == 200
    rows = matches.json()
    assert rows
    mid = next(r["id"] for r in rows if r.get("external_match_key") == "demo_001")
    detail = client.get(f"/api/matches/{mid}")
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["odds"]) == 3
    assert len(body["injuries"]) == 2
    export = client.post(f"/api/export/analysis/{mid}", params={"sandbox": True})
    assert export.status_code == 200
    assert "spreadsheetml" in export.headers["content-type"]
    assert export.content[:2] == b"PK"
