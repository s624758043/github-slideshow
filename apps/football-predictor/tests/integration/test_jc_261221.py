"""2026-12-21 live slate: Monday 001–005 all NO_PROBABILITY on cron without master."""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.application.model_max_plan import build_model_max_plan, load_model_slate
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "data" / "imports" / "live" / "jc_261221"
ISSUED_SUNDAY = ROOT / "data" / "imports" / "live" / "jc_261220" / "model_slate.json"
SUNDAY_SHA256 = "6bdbf73072e200eb0cf41e3e47811515817dfdc59c14d9f1fd5b89018b549aa4"


def test_slate_monday_all_no_probability():
    slate = load_model_slate(ROOT, "jc_261221")
    assert slate["model_version"] == "poisson-dc-0.4.4"
    assert slate["plan_version"] == "JC261221-POISSON-DC-0.4.4"
    assert len(slate["matches"]) == 5
    nos = [m["jc_match_no"] for m in slate["matches"]]
    assert nos == [f"周一{i:03d}" for i in range(1, 6)]
    for match in slate["matches"]:
        assert match["probability_status"] == "NO_PROBABILITY"
        assert match["htft_status"] == "NO_PROBABILITY"
        assert match["model_sources"] == {}
        assert match["published"] == {}
        assert match["handicap_line"] is None
        assert match["handicap"] == {}
    assert slate["matches"][0]["league"] == "澳超"
    assert slate["matches"][1]["league"] == "葡超"
    assert slate["matches"][2]["league"] == "英超"
    assert slate["matches"][0]["sp_reference"]["1x2"]["H"] == 1.6
    assert slate["matches"][1]["sp_reference"]["1x2"] is None
    assert slate["matches"][1]["sp_reference"]["handicap"]["line"] == 2
    assert slate["matches"][4]["sp_reference"]["1x2"]["A"] == 1.29
    assert slate["matches"][4]["home_team"] == "法马利康"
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
    engine = get_engine(f"sqlite:///{tmp_path / 'jc221.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    client = TestClient(create_app(session_factory=factory))
    imported = client.post("/api/import/named", json={"name": "jc_261221", "tier": "live"})
    assert imported.status_code == 200, imported.text
    result = imported.json()["result"]
    assert result["matches"] == 5
    assert result["external_lambdas"] == 0
    assert result["odds"] == 27
    rows = client.get("/api/matches").json()
    assert [r["jc_match_no"] for r in rows] == [f"周一{i:03d}" for i in range(1, 6)]
    assert rows[0]["league_code"] == "澳超"
    assert rows[0]["has_external_lambda"] is False
    assert rows[0]["odds_1x2"] == {"H": 1.6, "D": 3.78, "A": 4.0}
    assert rows[1]["odds_1x2"] == {}
    assert rows[0]["research_only"] is True
    assert BUNDLE.joinpath("matches.csv").is_file()
    assert BUNDLE.joinpath("model_slate.json").is_file()


def test_sunday_settlement_pending_exists_and_issued_unchanged():
    results = ROOT / "data" / "imports" / "live" / "jc_261220" / "results.csv"
    pending = ROOT / "data" / "imports" / "live" / "jc_261220" / "master_append_pending.csv"

    digest = hashlib.sha256(ISSUED_SUNDAY.read_bytes()).hexdigest()
    assert digest == SUNDAY_SHA256

    with results.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 15
    assert rows[0]["external_match_key"] == "jc261220_周日001"
    assert (rows[0]["ht_home_goals"], rows[0]["ht_away_goals"]) == ("0", "0")
    assert (rows[0]["ft_home_goals"], rows[0]["ft_away_goals"]) == ("1", "1")
    assert rows[4]["external_match_key"] == "jc261220_周日005"
    assert (rows[4]["ft_home_goals"], rows[4]["ft_away_goals"]) == ("2", "2")
    assert rows[11]["external_match_key"] == "jc261220_周日012"
    assert (rows[11]["ft_home_goals"], rows[11]["ft_away_goals"]) == ("3", "2")
    assert rows[14]["external_match_key"] == "jc261220_周日015"
    assert (rows[14]["ht_home_goals"], rows[14]["ht_away_goals"]) == ("1", "2")
    assert (rows[14]["ft_home_goals"], rows[14]["ft_away_goals"]) == ("2", "2")

    with pending.open(encoding="utf-8") as fh:
        pend = list(csv.DictReader(fh))
    assert len(pend) == 15
    assert pend[0]["home_team"] == "Adelaide United"
    assert pend[0]["ft_result"] == "D"
    assert pend[0]["total_goals"] == "2"
    assert pend[11]["home_team"] == "Arsenal"
    assert pend[11]["ft_result"] == "H"
    assert pend[14]["away_team"] == "Napoli"
    assert pend[0]["source"] == "settlement_append_90min"

    text = ISSUED_SUNDAY.read_text(encoding="utf-8")
    assert "JC261220-POISSON-DC-0.4.4" in text
    assert text.count("NO_PROBABILITY") >= 30
