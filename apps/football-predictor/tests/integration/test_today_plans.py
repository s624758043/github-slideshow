"""Today research plans: max-prob combos + missing SP marks + kickoff filter."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client_and_factory(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'today.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    return TestClient(create_app(session_factory=factory)), factory


def test_today_plans_max_prob_and_missing_sp(client_and_factory):
    client, _ = client_and_factory
    r = client.post("/api/import/named", json={"name": "jc_261205", "tier": "live"})
    assert r.status_code == 200

    out = client.post(
        "/api/plans/today",
        json={"include_kicked_off": True, "research_min_ev": -1.0},
    ).json()
    assert out["code"] == "RESEARCH_ONLY"
    assert out["research_only"] is True
    assert len(out["single_modes"]) == 16
    assert any("不写稳胆" in n for n in out.get("notes") or [])
    assert all("stake" not in p and "bankroll" not in p for p in (out.get("research_parlays") or {}).get("plans") or [])

    # 001/002 lack score/totals/htft SP → missing_sp on those plays
    m001 = next(x for x in out["single_modes"] if x["jc_match_no"] == "周六001")
    assert m001["plays"]["correct_score"]["available"] is True
    assert m001["plays"]["correct_score"]["missing_sp"] is True
    assert m001["plays"]["total_goals"]["missing_sp"] is True
    # 008 has score SP imported
    m008 = next(x for x in out["single_modes"] if x["jc_match_no"] == "周六008")
    assert m008["plays"]["correct_score"]["missing_sp"] is False
    assert m008["plays"]["correct_score"]["odds_decimal"]

    mixed3 = out["max_prob_combos"]["mixed"]["3x1"]
    assert mixed3["ok"] is True
    assert len(mixed3["legs"]) == 3
    assert mixed3["research_only"] is True
    plays = [leg["play_type"] for leg in mixed3["legs"]]
    # rotation should surface score / totals (htft may fall back if N/A)
    assert "correct_score" in plays
    assert "total_goals" in plays
    # by-play correct_score 2x1 exists
    cs2 = out["max_prob_combos"]["by_play"]["correct_score"]["2x1"]
    assert cs2["ok"] is True
    assert all(leg["play_type"] == "correct_score" for leg in cs2["legs"])

    # Formal gate still blocks research_only for value conclusions
    mid = m008["match_id"]
    val = client.post(
        f"/api/value/{mid}",
        json={"market_type": "jc_sp", "play_type": "1x2", "sandbox": False},
    ).json()
    assert val["code"] == "RESEARCH_ONLY"
    assert val["actionable"] is False


def test_today_plans_excludes_kicked_off(client_and_factory, monkeypatch):
    client, factory = client_and_factory
    client.post("/api/import/named", json={"name": "jc_261205", "tier": "live"})
    rows = client.get("/api/matches").json()
    # Mark earliest as kicked by generating with include_kicked_off False after
    # monkeypatching Now to mid-slate
    from app.application import today_plans as tp

    mid_time = datetime(2026, 12, 5, 14, 30, tzinfo=timezone.utc)  # after 001-003 BJ morning

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return mid_time if tz is None else mid_time.astimezone(tz)

    monkeypatch.setattr(tp, "datetime", Fixed)

    out = client.post("/api/plans/today", json={"include_kicked_off": False}).json()
    kicked = [m for m in out["matches"] if m["kicked_off"]]
    assert kicked, "expected some morning matches kicked off at fixed now"
    eligible = out["max_prob_combos"]["eligible_match_ids_late_first"]
    kicked_ids = {m["match_id"] for m in kicked}
    assert not (set(eligible) & kicked_ids)


def test_empty_research_gate_uses_model_max_slate(client_and_factory):
    """No imported matches: research parlays stay empty; published slate still returns a plan."""
    client, _ = client_and_factory
    out = client.post("/api/plans/today", json={"slate_name": "jc_261207"}).json()
    assert out["code"] == "RESEARCH_ONLY"
    assert out["exit"] == "model_max_prob"
    assert out["plan_version"] == "JC261207-MODEL-MAX-V0"
    assert out["research_parlays"]["plans"] == []
    plan = out["model_max_plan"]
    assert plan["uses_odds"] is False
    assert plan["direction"] == "model_only"
    legs = plan["best_combo"]["legs"]
    assert len(legs) == 5
    assert [leg["selection_key"] for leg in legs] == ["H", "H", "A", "H", "H"]
    assert legs[2]["prob_source"] == "poisson"
    assert "胜平负" in plan["share_markdown"]
    assert "情景" in plan["share_markdown"]
    m3 = next(m for m in plan["matches"] if m["jc_match_no"] == "周一003")
    assert m3["plays"]["htft"]["selection_key"] == "AA"
    assert m3["plays"]["correct_score"]["scenarios"][0]["origin"] == "情景"
    blob = str(plan)
    assert "stake" not in blob and "bankroll" not in blob
