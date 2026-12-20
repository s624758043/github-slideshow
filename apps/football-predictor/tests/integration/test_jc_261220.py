"""2026-12-20 live slate: Sunday 001–015 all NO_PROBABILITY on cron without master."""

from __future__ import annotations

import csv
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.application.model_max_plan import build_model_max_plan, load_model_slate
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "data" / "imports" / "live" / "jc_261220"


def test_slate_sunday_all_no_probability():
    slate = load_model_slate(ROOT, "jc_261220")
    assert slate["model_version"] == "poisson-dc-0.4.4"
    assert slate["plan_version"] == "JC261220-POISSON-DC-0.4.4"
    assert len(slate["matches"]) == 15
    nos = [m["jc_match_no"] for m in slate["matches"]]
    assert nos == [f"周日{i:03d}" for i in range(1, 16)]
    for match in slate["matches"]:
        assert match["probability_status"] == "NO_PROBABILITY"
        assert match["htft_status"] == "NO_PROBABILITY"
        assert match["model_sources"] == {}
        assert match["published"] == {}
        assert match["handicap_line"] is None
        assert match["handicap"] == {}
    assert slate["matches"][0]["league"] == "澳超"
    assert slate["matches"][4]["league"] == "法国杯"
    assert slate["matches"][5]["league"] == "英超"
    assert slate["matches"][0]["sp_reference"]["1x2"]["H"] == 2.14
    assert slate["matches"][10]["sp_reference"]["handicap"]["line"] == 1
    assert slate["matches"][14]["home_team"] == "亚特兰大"
    plan = build_model_max_plan(
        slate["matches"],
        plan_version=slate["plan_version"],
        slate_id=slate["slate_id"],
        source=slate["source"],
    )
    assert plan["uses_odds"] is False
    assert plan["best_combo"]["legs"] == []
    for row in plan["matches"]:
        assert row["plays"]["1x2"]["available"] is False
        assert row["plays"]["1x2"]["code"] == "NO_PROBABILITY"
        assert row["plays"]["htft"]["available"] is False
        assert row["plays"]["total_goals"]["available"] is False


def test_named_import_reprinted_odds_only(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'jc220.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    client = TestClient(create_app(session_factory=factory))
    imported = client.post("/api/import/named", json={"name": "jc_261220", "tier": "live"})
    assert imported.status_code == 200, imported.text
    result = imported.json()["result"]
    assert result["matches"] == 15
    assert result["external_lambdas"] == 0
    assert result["odds"] == 90
    rows = client.get("/api/matches").json()
    assert [r["jc_match_no"] for r in rows] == [f"周日{i:03d}" for i in range(1, 16)]
    assert rows[0]["league_code"] == "澳超"
    assert rows[0]["has_external_lambda"] is False
    assert rows[0]["odds_1x2"] == {"H": 2.14, "D": 3.7, "A": 2.49}
    assert rows[0]["research_only"] is True
    assert BUNDLE.joinpath("matches.csv").is_file()
    assert BUNDLE.joinpath("model_slate.json").is_file()


def test_saturday_and_friday008_settlement_pending_exists():
    results218 = ROOT / "data" / "imports" / "live" / "jc_261218" / "results.csv"
    pending218 = ROOT / "data" / "imports" / "live" / "jc_261218" / "master_append_pending.csv"
    results219 = ROOT / "data" / "imports" / "live" / "jc_261219" / "results.csv"
    pending219 = ROOT / "data" / "imports" / "live" / "jc_261219" / "master_append_pending.csv"
    slate219 = ROOT / "data" / "imports" / "live" / "jc_261219" / "model_slate.json"

    with results218.open(encoding="utf-8") as fh:
        rows218 = list(csv.DictReader(fh))
    assert len(rows218) == 8
    assert rows218[7]["external_match_key"] == "jc261218_周五008"
    assert (rows218[7]["ht_home_goals"], rows218[7]["ht_away_goals"]) == ("0", "0")
    assert (rows218[7]["ft_home_goals"], rows218[7]["ft_away_goals"]) == ("1", "0")

    with pending218.open(encoding="utf-8") as fh:
        pend218 = list(csv.DictReader(fh))
    assert len(pend218) == 8
    assert pend218[7]["home_team"] == "Vancouver Whitecaps"
    assert pend218[7]["ft_result"] == "H"
    assert pend218[7]["total_goals"] == "1"

    with results219.open(encoding="utf-8") as fh:
        rows219 = list(csv.DictReader(fh))
    assert len(rows219) == 19
    assert rows219[0]["external_match_key"] == "jc261219_周六001"
    assert (rows219[0]["ft_home_goals"], rows219[0]["ft_away_goals"]) == ("0", "0")
    assert rows219[5]["external_match_key"] == "jc261219_周六006"
    assert (rows219[5]["ft_home_goals"], rows219[5]["ft_away_goals"]) == ("1", "4")
    assert rows219[18]["external_match_key"] == "jc261219_周六019"
    assert (rows219[18]["ft_home_goals"], rows219[18]["ft_away_goals"]) == ("0", "3")

    with pending219.open(encoding="utf-8") as fh:
        pend219 = list(csv.DictReader(fh))
    assert len(pend219) == 19
    assert pend219[0]["home_team"] == "Mito Hollyhock"
    assert pend219[18]["away_team"] == "Juventus"
    assert pend219[0]["source"] == "settlement_append_90min"

    text = slate219.read_text(encoding="utf-8")
    assert "JC261219-POISSON-DC-0.4.4" in text
    assert text.count("NO_PROBABILITY") >= 38
