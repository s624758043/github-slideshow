"""End-to-end: verified 261205 matchday bundle → all plays, mixed parlay, single primary freeze."""

from __future__ import annotations

import csv
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.adapters.csv_excel import CsvExcelAdapter
from app.adapters.dtos import DataTier, FetchWindow
from app.api.routes import create_app
from app.application.freeze import FreezeError, freeze_prediction
from app.application.import_service import ImportService
from app.infrastructure import models as m
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "data" / "imports" / "live" / "jc_261205"
DEMO = ROOT / "data" / "imports" / "sandbox" / "demo_matchday"


@pytest.fixture()
def client_and_factory(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'ship.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    return TestClient(create_app(session_factory=factory)), factory


def _match_id(client: TestClient, no: str) -> int:
    rows = client.get("/api/matches").json()
    return next(r["id"] for r in rows if r["jc_match_no"] == no)


def test_named_import_matches_path_import(client_and_factory):
    client, _ = client_and_factory
    bundles = client.get("/api/import/bundles").json()
    assert any(b["name"] == "jc_261205" and b["tier"] == "live" for b in bundles)
    named = client.post("/api/import/named", json={"name": "jc_261205", "tier": "live"})
    assert named.status_code == 200, named.text
    body = named.json()
    assert body["name"] == "jc_261205"
    assert body["tier"] == "live"
    assert body["result"]["matches"] == 16
    rows = client.get("/api/matches").json()
    assert len(rows) == 16
    missing = client.post("/api/import/named", json={"name": "does_not_exist", "tier": "live"})
    assert missing.status_code == 404


def test_live_bundle_all_plays(client_and_factory):
    client, _ = client_and_factory
    out = client.post("/api/import/bundle", json={"path": str(BUNDLE)}).json()
    assert out["result"]["matches"] == 16
    assert out["result"]["external_lambdas"] == 16
    rows = client.get("/api/matches").json()
    assert len(rows) == 16
    assert all(r["fixture_verify_status"] == "VERIFIED_SCREENSHOT" for r in rows)
    assert {r["jc_match_no"] for r in rows} >= {"周六001", "周六019", "周六022"}

    bundesliga = client.get(f"/api/markets/{_match_id(client, '周六008')}").json()
    pred = bundesliga["prediction"]
    assert pred["probability_status"] == "OK"
    assert pred["param_selection"]["lambda_source"] == "external"
    assert pred["htft_status"] == "OK"
    assert pred["param_selection"]["ht_source"].startswith("league_ht_prior")
    assert len(pred["correct_score"]) == 31
    assert pred["one_x_two_calibrated"]["applies_to"] == "1x2 only"
    assert pred["one_x_two_calibrated"]["calibrated"] is False
    assert "未校准" in pred["one_x_two_calibrated"]["label"]
    assert "独立半场" in pred["htft_model_note"] or "半场+下半场" in pred["htft_model_note"]
    assert "尾部代理" in pred["handicap_note"] or "9,9" in pred["handicap_note"]
    plays = bundesliga["plays"]
    assert plays["1x2"]["quotes"] and plays["1x2"]["research_only"] is True
    assert plays["1x2"]["code"] == "RESEARCH_ONLY"
    assert plays["1x2"]["actionable"] is False
    assert plays["handicap"]["quotes"]
    for pt in ("total_goals", "correct_score", "htft"):
        assert plays[pt]["probs"], pt

    j1 = client.get(f"/api/markets/{_match_id(client, '周六001')}").json()
    assert j1["prediction"]["htft_status"] == "NOT_AVAILABLE"
    assert j1["plays"]["htft"]["code"] == "NOT_AVAILABLE"


def test_mixed_parlay_across_plays(client_and_factory):
    client, _ = client_and_factory
    client.post("/api/import/bundle", json={"path": str(BUNDLE)})
    a, b, c = (_match_id(client, n) for n in ("周六008", "周六011", "周六001"))
    body = {
        "legs": [
            {"match_id": a, "play_type": "1x2", "selection_key": "H"},
            {"match_id": b, "play_type": "total_goals", "selection_key": "3", "odds_decimal": 3.6},
            {"match_id": b, "play_type": "correct_score", "selection_key": "2-1", "odds_decimal": 8.5},
            {"match_id": c, "play_type": "handicap", "selection_key": "A"},
            {"match_id": c, "play_type": "htft", "selection_key": "HH", "odds_decimal": 3.5},
        ],
        "sizes": [2, 3],
        "multiplier": 1,
    }
    out = client.post("/api/parlays/mixed", json=body).json()
    assert out["ok"] is True
    assert out["research_only"] is True
    assert out["code"] == "RESEARCH_ONLY"
    assert out["summary"]["actionable_positive_ev"] == 0
    assert any(e["code"] == "NOT_AVAILABLE" for e in out["leg_errors"])  # J1 半全场
    # matches: a(1), b(2 picks), c(1) → 2串1: a-b 2 + a-c 1 + b-c 2 = 5; 3串1: 2
    assert out["summary"]["n_tickets"] == 7
    assert out["summary"]["total_stake"] == 14.0
    assert all(" " in leg for t in out["tickets"] for leg in t["legs"])

    missing = client.post(
        "/api/parlays/mixed",
        json={
            "legs": [
                {"match_id": a, "play_type": "correct_score", "selection_key": "1-0"},
                {"match_id": b, "play_type": "1x2", "selection_key": "H"},
            ],
            "sizes": [2],
        },
    ).json()
    assert missing["ok"] is False
    assert missing["leg_errors"][0]["code"] == "MISSING_ODDS"


def test_correct_score_limits_max_legs(client_and_factory):
    client, _ = client_and_factory
    client.post("/api/import/bundle", json={"path": str(BUNDLE)})
    nos = ["周六006", "周六007", "周六008", "周六009", "周六010"]
    legs = [
        {"match_id": _match_id(client, n), "play_type": "correct_score", "selection_key": "1-1", "odds_decimal": 6.5}
        for n in nos
    ]
    out = client.post("/api/parlays/mixed", json={"legs": legs, "sizes": [5]}).json()
    assert out["ok"] is False
    assert "最多 4 关" in out["message"]


def test_single_primary_freeze(client_and_factory):
    client, factory = client_and_factory
    client.post("/api/import/bundle", json={"path": str(BUNDLE)})
    mid = _match_id(client, "周六022")
    db = factory()
    before = datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc)
    first = freeze_prediction(db, mid, now=before)
    assert first["role"] == "primary" and len(first["payload_sha256"]) == 64
    with pytest.raises(FreezeError) as exc:
        freeze_prediction(db, mid, now=before)
    assert exc.value.code == "ALREADY_FROZEN"
    control = freeze_prediction(db, mid, role="control", note="对照", now=before)
    assert control["role"] == "control"
    with pytest.raises(FreezeError) as late:
        freeze_prediction(db, mid, role="control", now=datetime(2026, 12, 6, tzinfo=timezone.utc))
    assert late.value.code == "AFTER_KICKOFF"
    assert [f["role"] for f in client.get(f"/api/freeze/{mid}").json()] == ["primary", "control"]
    db.close()


def test_sandbox_bootstrap_has_all_plays(client_and_factory):
    client, _ = client_and_factory
    client.post("/api/bootstrap/sandbox")
    rows = client.get("/api/matches?include_simulated=true").json()
    mid = next(r["id"] for r in rows if r["jc_match_no"] == "沙盒001")
    out = client.get(f"/api/markets/{mid}").json()
    assert out["prediction"]["param_selection"]["lambda_source"] == "own_model"
    assert out["prediction"]["htft_status"] == "OK"
    for pt in ("1x2", "handicap", "total_goals", "correct_score", "htft"):
        assert out["plays"][pt]["quotes"], pt
        assert out["plays"][pt]["research_only"] is True


def test_multi_source_dedup_and_conflict(session, tmp_path):
    src = tmp_path / "a"
    shutil.copytree(DEMO, src)
    ImportService(session).import_bundle(
        CsvExcelAdapter(src, force_tier=DataTier.MANUAL), FetchWindow(), source_path=str(src)
    )
    n_before = len(session.scalars(select(m.Match)).all())

    other = tmp_path / "b"
    other.mkdir()
    with (src / "matches.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    hist = rows[0]
    dup = dict(hist, external_match_key="other_source_key", kickoff_at=hist["kickoff_at"][:10] + "T15:30:00Z")
    with (other / "matches.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(hist.keys()))
        w.writeheader()
        w.writerow(dup)
    with (other / "results.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh, fieldnames=["external_match_key", "ft_home_goals", "ft_away_goals", "source_name", "collected_at"]
        )
        w.writeheader()
        w.writerow(
            {
                "external_match_key": "other_source_key",
                "ft_home_goals": 9,
                "ft_away_goals": 9,
                "source_name": "csv:other",
                "collected_at": "2025-12-01T00:00:00Z",
            }
        )
    res = ImportService(session).import_bundle(
        CsvExcelAdapter(other, force_tier=DataTier.MANUAL), FetchWindow(), source_path=str(other)
    )
    assert res.deduplicated == 1 and res.conflicts == 1
    assert len(session.scalars(select(m.Match)).all()) == n_before


def test_bundle_builder_rejects_unverified_and_conflicts(tmp_path):
    bundle = tmp_path / "jc"
    (bundle / "source").mkdir(parents=True)
    with (BUNDLE / "source" / "fixtures.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    fields = list(rows[0].keys())
    clash = dict(rows[1], home_team_key="Yokohama FC", home_cn="横滨FC")
    unverified = dict(rows[2], fixture_verify_status="UNVERIFIED")
    with (bundle / "source" / "fixtures.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows([rows[0], rows[1], clash, unverified])
    shutil.copyfile(BUNDLE / "source" / "lambdas.csv", bundle / "source" / "lambdas.csv")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_jingcai_bundle.py"), str(bundle), "--collected-at", "2026-12-05T02:45:00Z"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "conflict: 1" in proc.stdout and "skipped: 1" in proc.stdout
    with (bundle / "matches.csv").open(encoding="utf-8") as fh:
        assert [r["jc_match_no"] for r in csv.DictReader(fh)] == ["周六001"]
    with (bundle / "external_lambdas.csv").open(encoding="utf-8") as fh:
        assert [r["external_match_key"] for r in csv.DictReader(fh)] == ["jc261205_周六001"]


def test_research_auto_parlays_from_jc_261205(client_and_factory):
    """Today's 16 RESEARCH_ONLY matches still get non-empty research 2/3/6 plans via SP."""
    client, _ = client_and_factory
    client.post("/api/import/named", json={"name": "jc_261205", "tier": "live"})
    rows = client.get("/api/matches").json()
    assert len(rows) == 16
    formal = client.post(
        "/api/parlays/generate",
        json={"match_ids": [r["id"] for r in rows], "min_ev": 0.0, "research_mode": False},
    ).json()
    assert formal.get("plans") == [] or formal.get("code") == "NO_SUITABLE_OPPORTUNITY"

    research = client.post(
        "/api/parlays/generate",
        json={
            "match_ids": [r["id"] for r in rows],
            "min_ev": -1.0,  # research filter; still requires real SP on 1x2/handicap
            "parlay_types": ["2x1", "3x1", "6x1"],
            "research_mode": True,
        },
    ).json()
    assert research["code"] == "RESEARCH_ONLY"
    assert research["research_only"] is True
    assert "研究" in research["message"]
    assert research["plans"], research.get("message")
    assert all(p.get("research_only") for p in research["plans"])
    plays = {leg["play_type"] for p in research["plans"] for leg in p["legs"]}
    assert plays <= {"1x2", "handicap"}
    assert all(leg["odds_decimal"] and leg["odds_decimal"] > 1 for p in research["plans"] for leg in p["legs"])
    # research path must not invent odds or attach formal stake / bankroll fields
    for p in research["plans"]:
        assert "stake" not in p and "bankroll" not in p and "purchase" not in p
        assert "稳胆" not in (p.get("parlay_type") or "")
    assert any("不写稳胆" in n for n in (research.get("notes") or []))


def test_research_only_and_stale_warnings(client_and_factory):
    client, _ = client_and_factory
    client.post("/api/import/bundle", json={"path": str(BUNDLE)})
    # 004 A-League last=2026-05-23 → STALE; large model-market gap → DIVERGENCE
    mid = _match_id(client, "周六004")
    out = client.get(f"/api/markets/{mid}").json()
    warns = " ".join(out["prediction"].get("warnings") or [])
    assert "STALE_LAMBDA" in warns
    assert "MODEL_MARKET_DIVERGENCE" in warns
    assert out["plays"]["1x2"]["code"] == "RESEARCH_ONLY"
    assert out["plays"]["1x2"]["actionable"] is False
    # Mixed parlay on three research legs with big research EV → still RESEARCH_ONLY
    a, b, c = (_match_id(client, n) for n in ("周六004", "周六017", "周六019"))
    body = {
        "legs": [
            {"match_id": a, "play_type": "1x2", "selection_key": "A"},
            {"match_id": b, "play_type": "1x2", "selection_key": "H"},
            {"match_id": c, "play_type": "1x2", "selection_key": "H"},
        ],
        "sizes": [2, 3],
    }
    mix = client.post("/api/parlays/mixed", json=body).json()
    assert mix["code"] == "RESEARCH_ONLY"
    assert mix["research_only"] is True
    assert mix["summary"]["actionable_positive_ev"] == 0
    assert any(t["ev"] > 0 for t in mix["tickets"])  # research numbers may be positive
