"""2026-12-16 live slate: Wednesday 001–007 all NO_PROBABILITY on cron without master."""

from __future__ import annotations

import csv
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.routes import create_app
from app.application.model_max_plan import build_model_max_plan, load_model_slate
from app.infrastructure.db import get_engine, get_session_factory, init_db

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "data" / "imports" / "live" / "jc_261216"


def test_slate_wednesday_all_no_probability():
    slate = load_model_slate(ROOT, "jc_261216")
    assert slate["model_version"] == "poisson-dc-0.4.4"
    assert slate["plan_version"] == "JC261216-POISSON-DC-0.4.4"
    assert len(slate["matches"]) == 7
    nos = [m["jc_match_no"] for m in slate["matches"]]
    assert nos == [f"周三00{i}" for i in range(1, 8)]
    for match in slate["matches"]:
        assert match["probability_status"] == "NO_PROBABILITY"
        assert match["htft_status"] == "NO_PROBABILITY"
        assert match["model_sources"] == {}
        assert match["published"] == {}
    assert slate["matches"][0]["sp_reference"]["1x2"]["A"] == 1.69
    assert slate["matches"][1]["handicap_line"] == -1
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
    engine = get_engine(f"sqlite:///{tmp_path / 'jc216.db'}")
    init_db(engine)
    factory = get_session_factory(engine)
    client = TestClient(create_app(session_factory=factory))
    imported = client.post("/api/import/named", json={"name": "jc_261216", "tier": "live"})
    assert imported.status_code == 200, imported.text
    result = imported.json()["result"]
    assert result["matches"] == 7
    assert result["external_lambdas"] == 0
    assert result["odds"] >= 30
    rows = client.get("/api/matches").json()
    assert [r["jc_match_no"] for r in rows] == [f"周三00{i}" for i in range(1, 8)]
    assert rows[0]["league_code"] == "日职"
    assert rows[0]["has_external_lambda"] is False
    assert rows[0]["odds_1x2"] == {"H": 3.60, "D": 3.70, "A": 1.69}
    assert rows[0]["research_only"] is True
    assert BUNDLE.joinpath("matches.csv").is_file()
    assert BUNDLE.joinpath("model_slate.json").is_file()


def test_tuesday_settlement_pending_exists():
    results = ROOT / "data" / "imports" / "live" / "jc_261215" / "results.csv"
    pending = ROOT / "data" / "imports" / "live" / "jc_261215" / "master_append_pending.csv"
    with results.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["external_match_key"] == "jc261215_周二001"
    assert (rows[0]["ht_home_goals"], rows[0]["ht_away_goals"]) == ("0", "1")
    assert (rows[0]["ft_home_goals"], rows[0]["ft_away_goals"]) == ("0", "1")
    with pending.open(encoding="utf-8") as fh:
        pend = list(csv.DictReader(fh))
    assert len(pend) == 1
    assert pend[0]["home_team"] == "Adelaide United"
    assert pend[0]["ft_result"] == "A"
    assert pend[0]["source"] == "settlement_append_90min"
