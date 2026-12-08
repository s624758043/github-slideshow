"""Production score output is the full board and the tail, not a single cell."""

from __future__ import annotations

from app.application.model_max_plan import build_model_max_plan
from app.domain.score_output import publish

FIVE = (
    ("001", 1.39, 1.19, (2, 1), 3),
    ("002", 1.35, 1.16, (3, 1), 4),
    ("003", 1.29, 1.55, (0, 1), 1),
    ("004", 1.38, 0.81, (6, 1), 7),
    ("005", 1.57, 1.03, (4, 2), 6),
)


def test_published_board_keeps_poisson_cells_and_reports_the_tail():
    for _no, lh, la, _score, _goals in FIVE:
        published = publish(lh, la)
        poisson = published["poisson"]
        tail = published["negative_binomial"]
        assert published["max_cell_is_not_a_recommendation"] is True
        assert tail["replaces_poisson"] is False
        assert poisson["max_cell"]["score"] in {"1-1", "1-0", "2-1"}
        assert tail["max_cell"]["score"] in {"1-1", "1-0", "2-1"}
        assert published["max_cell_left_cluster"] is False
        probs = poisson["total_goals"]["p"]
        assert abs(sum(probs.values()) - 1.0) < 1e-9
        assert abs(
            poisson["total_goals"]["band_0_1"]
            + poisson["total_goals"]["band_2_3"]
            + poisson["total_goals"]["band_4_plus"]
            - 1.0
        ) < 1e-9
        assert poisson["total_goals"]["mode"] == 2
        assert tail["total_goals"]["mode"] == 2
        assert tail["total_goals"]["band_4_plus"] - poisson["total_goals"]["band_4_plus"] < 0.01
        assert len(poisson["top_cells"]) == 8
        assert poisson["gap_percentage_points"] > 0


def test_plan_prints_the_board_when_the_model_published_it():
    published = publish(1.39, 1.19)
    plan = build_model_max_plan(
        [
            {
                "jc_match_no": "周一001",
                "home_team": "威尼斯",
                "away_team": "萨索洛",
                "one_x_two": {"H": 0.43, "D": 0.25, "A": 0.32},
                "total_goals": {"2": published["poisson"]["total_goals"]["p"]["2"]},
                "correct_score_poisson": {"1-1": published["poisson"]["max_cell"]["probability"]},
                "published": published,
                "htft_status": "NOT_AVAILABLE",
            }
        ]
    )
    text = plan["share_markdown"]
    assert "最大格 1-1" in text
    assert "次格 1-0" in text
    assert "P(0)…P(5+)" in text
    assert "4+" in text
    assert "不替换泊松" in text
    assert plan["matches"][0]["plays"]["correct_score"]["published"]["poisson"]["max_cell"]["score"] == "1-1"
