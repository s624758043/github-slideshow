"""2026-12-15 live slate: Tuesday 001 A-League has no production probability."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.application.model_max_plan import build_model_max_plan, load_model_slate
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "data" / "imports" / "live" / "jc_261215"


def test_slate_tuesday_is_no_probability():
    slate = load_model_slate(ROOT, "jc_261215")
    assert slate["model_version"] == "poisson-dc-0.4.2"
    assert slate["plan_version"] == "JC261215-POISSON-DC-0.4.2"
    assert len(slate["matches"]) == 1
    match = slate["matches"][0]
    assert match["jc_match_no"] == "周二001"
    assert match["probability_status"] == "NO_PROBABILITY"
    assert match["htft_status"] == "NO_PROBABILITY"
    assert match["model_sources"] == {}
    assert match["sp_reference"]["1x2"]["H"] == 1.96
    plan = build_model_max_plan(
        slate["matches"],
        plan_version=slate["plan_version"],
        slate_id=slate["slate_id"],
        source=slate["source"],
    )
    assert plan["uses_odds"] is False
    assert plan["best_combo"]["legs"] == []
    row = plan["matches"][0]
    assert row["plays"]["1x2"]["available"] is False
    assert row["plays"]["1x2"]["code"] == "NO_PROBABILITY"
    assert row["plays"]["htft"]["available"] is False
    assert row["plays"]["total_goals"]["available"] is False


def test_named_import_reprinted_odds_only(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'jc215.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    client = TestClient(create_app(session_factory=factory))
    imported = client.post("/api/import/named", json={"name": "jc_261215", "tier": "live"})
    assert imported.status_code == 200, imported.text
    result = imported.json()["result"]
    assert result["matches"] == 1
    assert result["external_lambdas"] == 0
    assert result["odds"] >= 6
    rows = client.get("/api/matches").json()
    assert rows[0]["jc_match_no"] == "周二001"
    assert rows[0]["league_code"] == "澳超"
    assert rows[0]["has_external_lambda"] is False
    assert rows[0]["odds_1x2"] == {"H": 1.96, "D": 3.56, "A": 2.87}
    assert rows[0]["research_only"] is True
    assert BUNDLE.joinpath("matches.csv").is_file()
    assert BUNDLE.joinpath("model_slate.json").is_file()


def test_monday_results_file_has_six_ft_scores():
    import csv

    path = ROOT / "data" / "imports" / "live" / "jc_261214" / "results.csv"
    with path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["external_match_key"] for r in rows] == [
        f"jc261214_周一00{i}" for i in range(1, 7)
    ]
    assert (rows[0]["ft_home_goals"], rows[0]["ft_away_goals"]) == ("4", "0")
    assert (rows[1]["ft_home_goals"], rows[1]["ft_away_goals"]) == ("1", "2")
    assert all(r["source_name"] == "settlement_append_90min" for r in rows)


def test_tuesday_issued_slate_untouched_no_probability():
    slate = load_model_slate(ROOT, "jc_261215")
    assert slate["model_version"] == "poisson-dc-0.4.2"
    assert slate["matches"][0]["probability_status"] == "NO_PROBABILITY"
    assert slate["matches"][0]["model_sources"] == {}
