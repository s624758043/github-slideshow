"""Model-max plan: odds never choose the side; scenarios do not rewrite probabilities."""

from __future__ import annotations

import json
from pathlib import Path

from app.application.model_max_plan import build_model_max_plan, load_model_slate

ROOT = Path(__file__).resolve().parents[2]


def test_odds_and_market_do_not_choose_direction():
    base = {
        "jc_match_no": "T1",
        "home_team": "主",
        "away_team": "客",
        "model_sources": {
            "market": {"H": 0.05, "D": 0.05, "A": 0.90},
            "poisson": {"H": 0.42, "D": 0.30, "A": 0.28},
            "elo": {"H": 0.31, "D": 0.29, "A": 0.40},
        },
        "total_goals": {"2": 0.20},
        "correct_score_poisson": {"1-1": 0.11},
        "htft_status": "NOT_AVAILABLE",
        "htft": {"AA": 0.99},
        "score_scenarios": [{"score": "0-1", "cell_prob": 0.08, "why": "近况"}],
        "sp_reference": {"1x2": {"H": 9.0, "D": 3.2, "A": 1.2}},
    }
    flipped = {
        **base,
        "sp_reference": {"1x2": {"H": 1.1, "D": 3.2, "A": 9.5}},
    }
    a = build_model_max_plan([base], plan_version="T")
    b = build_model_max_plan([flipped], plan_version="T")
    leg_a = a["best_combo"]["legs"][0]
    leg_b = b["best_combo"]["legs"][0]
    assert leg_a["play_type"] == "1x2"
    assert leg_a["selection_key"] == "H"
    assert leg_a["prob_source"] == "poisson"
    assert leg_a["selection_key"] == leg_b["selection_key"]
    assert leg_a["sp_reference"] == 9.0
    assert leg_b["sp_reference"] == 1.1
    assert leg_a["sp_role"] == "对照"
    assert a["matches"][0]["plays"]["htft"]["code"] == "NOT_AVAILABLE"
    assert a["matches"][0]["plays"]["htft"]["available"] is False
    score = a["matches"][0]["plays"]["correct_score"]
    assert score["poisson_mode"]["selection_key"] == "1-1"
    assert score["poisson_mode"]["model_prob"] == 0.11
    assert score["scenarios"][0]["selection_key"] == "0-1"
    assert score["scenarios"][0]["origin"] == "情景"
    assert score["scenarios"][0]["model_prob"] == 0.08


def test_cross_play_picks_htft_when_it_is_larger():
    plan = build_model_max_plan(
        [
            {
                "jc_match_no": "T2",
                "home_team": "主",
                "away_team": "客",
                "one_x_two": {"H": 0.40, "D": 0.30, "A": 0.30},
                "total_goals": {"1": 0.22},
                "correct_score_poisson": {"1-0": 0.12},
                "htft_status": "OK",
                "htft": {"HH": 0.70, "AA": 0.05},
            }
        ]
    )
    leg = plan["best_combo"]["legs"][0]
    assert leg["play_type"] == "htft"
    assert leg["selection_key"] == "HH"
    assert leg["model_prob"] == 0.70


def test_scenario_cell_does_not_replace_poisson_number():
    plan = build_model_max_plan(
        [
            {
                "jc_match_no": "T3",
                "home_team": "主",
                "away_team": "客",
                "one_x_two": {"A": 0.50},
                "correct_score_poisson": {"1-1": 0.125, "0-1": 0.090},
                "score_scenarios": [{"score": "0-1", "cell_prob": 0.50, "why": "试图改数字"}],
                "htft_status": "NOT_AVAILABLE",
            }
        ]
    )
    score = plan["matches"][0]["plays"]["correct_score"]
    scenario = next(it for it in score["scenarios"] if it["selection_key"] == "0-1")
    assert scenario["model_prob"] == 0.090
    assert score["poisson_mode"]["model_prob"] == 0.125
    assert plan["best_combo"]["legs"][0]["play_type"] == "1x2"


def test_jc_261207_slate_five_matches():
    slate = load_model_slate(ROOT, "jc_261207")
    plan = build_model_max_plan(
        slate["matches"],
        plan_version=slate["plan_version"],
        slate_id=slate["slate_id"],
        source=slate["source"],
    )
    assert plan["plan_version"] == "JC261207-MODEL-MAX-V0"
    assert plan["uses_odds"] is False
    legs = plan["best_combo"]["legs"]
    assert [leg["jc_match_no"] for leg in legs] == ["周一001", "周一002", "周一003", "周一004", "周一005"]
    assert [leg["play_type"] for leg in legs] == ["1x2"] * 5
    assert [leg["selection_key"] for leg in legs] == ["H", "H", "A", "H", "H"]
    assert [leg["prob_source"] for leg in legs] == ["poisson", "poisson", "poisson", "elo", "elo"]
    assert legs[0]["model_prob"] == 0.430
    assert legs[2]["model_prob"] == 0.434
    assert legs[3]["model_prob"] == 0.595

    m1 = plan["matches"][0]
    assert m1["plays"]["htft"]["selection_key"] == "HH"
    assert m1["plays"]["total_goals"]["selection_key"] == "2"
    scenarios = [it["selection_key"] for it in m1["plays"]["correct_score"]["scenarios"]]
    assert scenarios == ["0-0", "0-1", "1-2"]
    assert m1["plays"]["correct_score"]["poisson_mode"]["selection_key"] == "1-1"
    assert all(it["origin"] == "情景" for it in m1["plays"]["correct_score"]["scenarios"])

    row4 = next(r for r in plan["rows"] if r["jc_match_no"] == "周一004")
    assert "59.5%" in row4["one_x_two"] and "泊松" in row4["one_x_two"]
    assert "合计 2.53%" in plan["share_markdown"]

    m4 = plan["matches"][3]["plays"]["correct_score"]
    both = next(it for it in m4["scenarios"] if it["selection_key"] == "1-0")
    assert both["origin"] == "情景+泊松格子"
    assert both["model_prob"] == 0.155
    assert m4["poisson_mode"]["selection_key"] == "1-0"

    blob = json.dumps(plan, ensure_ascii=False)
    for banned in ("稳胆", "主推", "值得购买", "注数", "stake", "bankroll"):
        assert banned not in blob
    assert all(m["plays"]["htft"]["available"] is True for m in plan["matches"])
    assert plan["best_combo"]["combined_model_prob"] == round(
        0.430 * 0.426 * 0.434 * 0.595 * 0.535, 8
    )


def test_jc_261214_slate_freezes_issued_monday_card():
    """Issued JC20261214 numbers stay frozen; SP never flips direction."""
    slate = load_model_slate(ROOT, "jc_261214")
    assert slate["plan_version"] == "JC261214-MODEL-MAX-V0"
    assert len(slate["matches"]) == 6
    plan = build_model_max_plan(
        slate["matches"],
        plan_version=slate["plan_version"],
        slate_id=slate["slate_id"],
        source=slate["source"],
    )
    assert plan["uses_odds"] is False
    assert plan["direction"] == "model_only"
    legs = plan["best_combo"]["legs"]
    assert [leg["jc_match_no"] for leg in legs] == [
        "周一001",
        "周一002",
        "周一003",
        "周一004",
        "周一005",
        "周一006",
    ]
    assert [leg["play_type"] for leg in legs] == ["1x2"] * 6
    assert [leg["selection_key"] for leg in legs] == ["H", "H", "A", "H", "H", "H"]
    assert [leg["prob_source"] for leg in legs] == [
        "poisson",
        "poisson",
        "poisson",
        "poisson",
        "elo",
        "elo",
    ]
    assert legs[0]["model_prob"] == 0.702
    assert legs[1]["model_prob"] == 0.747
    assert legs[2]["model_prob"] == 0.492
    assert legs[3]["model_prob"] == 0.508
    assert legs[4]["model_prob"] == 0.479
    assert legs[5]["model_prob"] == 0.739

    m3 = plan["matches"][2]
    assert m3["plays"]["htft"]["available"] is False
    assert m3["plays"]["htft"]["code"] == "NOT_AVAILABLE"
    assert plan["matches"][0]["plays"]["htft"]["selection_key"] == "HH"
    assert plan["matches"][1]["plays"]["correct_score"]["poisson_mode"]["selection_key"] == "2-0"

    raw = next(r for r in slate["matches"] if r["jc_match_no"] == "周一004")
    assert raw["handicap_line"] == 1.0
    assert raw["handicap"]["H"] == 0.762
    # market favorite is away; model stays home — odds must not flip
    assert raw["sp_reference"]["1x2"]["A"] == 1.58
    assert legs[3]["selection_key"] == "H"

    assert plan["best_combo"]["combined_model_prob"] == round(
        0.702 * 0.747 * 0.492 * 0.508 * 0.479 * 0.739, 8
    )
    blob = json.dumps(plan, ensure_ascii=False)
    for banned in ("稳胆", "主推", "值得购买", "注数", "stake", "bankroll"):
        assert banned not in blob
