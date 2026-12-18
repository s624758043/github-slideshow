"""2026-12-18 live slate: Friday 001–008 all NO_PROBABILITY on cron without master."""

from __future__ import annotations

import csv
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.application.model_max_plan import build_model_max_plan, load_model_slate
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "data" / "imports" / "live" / "jc_261218"


def test_slate_friday_all_no_probability():
    slate = load_model_slate(ROOT, "jc_261218")
    assert slate["model_version"] == "poisson-dc-0.4.4"
    assert slate["plan_version"] == "JC261218-POISSON-DC-0.4.4"
    assert len(slate["matches"]) == 8
    nos = [m["jc_match_no"] for m in slate["matches"]]
    assert nos == [f"周五00{i}" for i in range(1, 9)]
    for match in slate["matches"]:
        assert match["probability_status"] == "NO_PROBABILITY"
        assert match["htft_status"] == "NO_PROBABILITY"
        assert match["model_sources"] == {}
        assert match["published"] == {}
        assert match["handicap_line"] is None
        assert match["handicap"] == {}
    assert slate["matches"][0]["league"] == "澳超"
    assert slate["matches"][1]["league"] == "法国杯"
    assert slate["matches"][5]["league"] == "德甲"
    assert slate["matches"][0]["sp_reference"]["1x2"]["H"] == 1.58
    assert slate["matches"][5]["sp_reference"]["1x2"]["A"] == 6.55
    assert slate["matches"][3]["sp_reference"]["handicap"]["line"] == 1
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
    engine = get_engine(f"sqlite:///{tmp_path / 'jc218.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    client = TestClient(create_app(session_factory=factory))
    imported = client.post("/api/import/named", json={"name": "jc_261218", "tier": "live"})
    assert imported.status_code == 200, imported.text
    result = imported.json()["result"]
    assert result["matches"] == 8
    assert result["external_lambdas"] == 0
    assert result["odds"] == 48
    rows = client.get("/api/matches").json()
    assert [r["jc_match_no"] for r in rows] == [f"周五00{i}" for i in range(1, 9)]
    assert rows[0]["league_code"] == "澳超"
    assert rows[0]["has_external_lambda"] is False
    assert rows[0]["odds_1x2"] == {"H": 1.58, "D": 3.65, "A": 4.3}
    assert rows[0]["research_only"] is True
    assert BUNDLE.joinpath("matches.csv").is_file()
    assert BUNDLE.joinpath("model_slate.json").is_file()


def test_thursday_settlement_pending_exists():
    results = ROOT / "data" / "imports" / "live" / "jc_261217" / "results.csv"
    pending = ROOT / "data" / "imports" / "live" / "jc_261217" / "master_append_pending.csv"
    slate = ROOT / "data" / "imports" / "live" / "jc_261217" / "model_slate.json"
    with results.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 8
    assert rows[0]["external_match_key"] == "jc261217_周四001"
    assert (rows[0]["ht_home_goals"], rows[0]["ht_away_goals"]) == ("0", "1")
    assert (rows[0]["ft_home_goals"], rows[0]["ft_away_goals"]) == ("2", "1")
    assert rows[7]["external_match_key"] == "jc261217_周四008"
    assert (rows[7]["ft_home_goals"], rows[7]["ft_away_goals"]) == ("1", "2")
    assert (rows[5]["ft_home_goals"], rows[5]["ft_away_goals"]) == ("6", "0")
    with pending.open(encoding="utf-8") as fh:
        pend = list(csv.DictReader(fh))
    assert len(pend) == 8
    assert pend[0]["home_team"] == "Red Star Belgrade"
    assert pend[0]["ft_result"] == "H"
    assert pend[0]["total_goals"] == "3"
    assert pend[7]["away_team"] == "Getafe"
    assert pend[7]["ft_result"] == "A"
    assert pend[0]["source"] == "settlement_append_90min"
    # issued Thursday slate must remain frozen NO_PROBABILITY
    text = slate.read_text(encoding="utf-8")
    assert "JC261217-POISSON-DC-0.4.4" in text
    assert text.count("NO_PROBABILITY") >= 16
