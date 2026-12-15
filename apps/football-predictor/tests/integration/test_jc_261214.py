"""2026-12-14 live bundle: six fixtures, reprinted odds, frozen 0.4.2 lambdas."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.routes import create_app
from app.application.model_max_plan import build_model_max_plan, load_model_slate
from app.infrastructure import models as m
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "data" / "imports" / "live" / "jc_261214"
LAMBDAS = {
    "周一001": (2.95, 1.22),
    "周一002": (2.56, 0.75),
    "周一003": (0.78, 1.37),
    "周一004": (1.58, 0.98),
    "周一005": (1.22, 1.12),
    "周一006": (1.94, 0.97),
}


def test_slate_six_matches_use_published_042():
    slate = load_model_slate(ROOT, "jc_261214")
    assert slate["model_version"] == "poisson-dc-0.4.2"
    assert slate["plan_version"] == "JC261214-POISSON-DC-0.4.2"
    plan = build_model_max_plan(
        slate["matches"],
        plan_version=slate["plan_version"],
        slate_id=slate["slate_id"],
        source=slate["source"],
    )
    legs = plan["best_combo"]["legs"]
    assert [leg["jc_match_no"] for leg in legs] == list(LAMBDAS)
    assert [leg["selection_key"] for leg in legs] == ["H", "H", "A", "H", "H", "H"]
    assert [leg["prob_source"] for leg in legs] == [
        "poisson",
        "poisson",
        "poisson",
        "poisson",
        "elo",
        "elo",
    ]
    assert legs[0]["model_prob"] == 0.724
    assert legs[4]["model_prob"] == 0.479
    m3 = next(row for row in plan["matches"] if row["jc_match_no"] == "周一003")
    assert m3["plays"]["htft"]["available"] is False
    assert m3["plays"]["htft"]["code"] == "NOT_AVAILABLE"
    row1 = next(row for row in plan["rows"] if row["jc_match_no"] == "周一001")
    assert "众数 4" in row1["total_goals"]
    assert "5+" in row1["total_goals"]
    assert plan["uses_odds"] is False


def test_named_import_keeps_reprinted_odds_off_lambda(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'jc.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    client = TestClient(create_app(session_factory=factory))
    imported = client.post("/api/import/named", json={"name": "jc_261214", "tier": "live"})
    assert imported.status_code == 200, imported.text
    result = imported.json()["result"]
    assert result["matches"] == 6
    assert result["external_lambdas"] == 6
    assert result["odds"] == 33

    rows = client.get("/api/matches").json()
    assert [r["jc_match_no"] for r in rows] == list(LAMBDAS)
    assert rows[0]["league_code"] == "荷乙"
    assert rows[0]["odds_1x2"] == {}
    assert rows[0]["kickoff_at"].startswith("2026-12-14T19:00:00")

    with factory() as db:
        odds = db.scalars(select(m.Odds)).all()
        assert odds
        assert all(o.source_name and o.source_name.startswith("转载") for o in odds)
        five = [
            o.odds_decimal
            for o in odds
            if o.play_type == "1x2" and o.selection_key == "H" and o.match_id == rows[4]["id"]
        ]
        assert sorted(five) == [2.49, 2.52]
        lams = db.scalars(select(m.ExternalLambda)).all()
        by_match = {row.jc_match_no: row.id for row in db.scalars(select(m.Match))}
        got = {
            no: (float(lam.lambda_home), float(lam.lambda_away), lam.model_tag)
            for lam in lams
            for no, mid in by_match.items()
            if lam.match_id == mid
        }
        for no, (lh, la) in LAMBDAS.items():
            assert got[no] == (lh, la, "poisson-dc-0.4.2")

    pred = client.post(f"/api/predict/{rows[0]['id']}", json={"sandbox": False}).json()
    assert pred["lambda_home"] == 2.95
    assert pred["lambda_away"] == 1.22
    # The λ is the frozen external 0.4.2 number. The service that serves it is 0.4.3.
    assert pred["model_version"] == "poisson-dc-0.4.3"
    assert pred["param_selection"]["lambda_source"] == "external"
    assert BUNDLE.joinpath("matches.csv").is_file()
