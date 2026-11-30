"""HC-01 .. HC-10 handicap settlement tests."""

from __future__ import annotations

from app.domain.markets import handicap_quarter_probs, handicap_three_way_probs
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.settlement import (
    HandicapThreeWay,
    QuarterOutcome,
    TailScoreProxy,
    settle_handicap_quarter,
    settle_handicap_three_way,
    split_quarter_line,
)


def test_hc01_2_1_line_minus_1_draw() -> None:
    assert settle_handicap_three_way(2, 1, -1) == HandicapThreeWay.DRAW


def test_hc02_2_0_line_minus_1_win() -> None:
    assert settle_handicap_three_way(2, 0, -1) == HandicapThreeWay.WIN


def test_hc03_1_1_line_minus_1_lose() -> None:
    assert settle_handicap_three_way(1, 1, -1) == HandicapThreeWay.LOSE


def test_hc04_1_0_line_minus_half_win_no_draw() -> None:
    assert settle_handicap_three_way(1, 0, -0.5) == HandicapThreeWay.WIN
    # half line never draws for integer scores
    for h in range(0, 5):
        for a in range(0, 5):
            assert settle_handicap_three_way(h, a, -0.5) != HandicapThreeWay.DRAW


def test_hc05_0_0_line_minus_half_lose() -> None:
    assert settle_handicap_three_way(0, 0, -0.5) == HandicapThreeWay.LOSE


def test_hc06_2_0_line_minus_1_5_win() -> None:
    assert settle_handicap_three_way(2, 0, -1.5) == HandicapThreeWay.WIN


def test_hc07_2_1_line_minus_1_5_lose() -> None:
    assert settle_handicap_three_way(2, 1, -1.5) == HandicapThreeWay.LOSE


def test_hc08_quarter_1_0_line_minus_0_25_win_half() -> None:
    assert split_quarter_line(-0.25) == (0.0, -0.5)
    # 1-0: win on 0, win on -0.5 → full win actually? margin on 0 = 1; on -0.5 = 0.5 → both win → WIN
    assert settle_handicap_quarter(1, 0, -0.25) == QuarterOutcome.WIN
    # 0-0: push on 0, lose on -0.5 → lose_half
    assert settle_handicap_quarter(0, 0, -0.25) == QuarterOutcome.LOSE_HALF


def test_hc09_matrix_handicap_sums_to_one() -> None:
    matrix = build_dixon_coles_matrix(1.4, 1.1, rho=-0.05)
    probs = handicap_three_way_probs(matrix, -1.0)
    assert abs(sum(probs.values()) - 1.0) < 1e-9


def test_hc10_tail_proxy_explicit() -> None:
    proxy = TailScoreProxy()
    assert (proxy.home_goals, proxy.away_goals) == (9, 9)
    matrix = build_dixon_coles_matrix(2.5, 2.5, rho=-0.05)
    assert matrix.tail_prob >= 0
    probs = handicap_three_way_probs(matrix, 0.0, tail_proxy=proxy)
    # (9,9)+0 → draw contribution from tail
    assert abs(sum(probs.values()) - 1.0) < 1e-9
    q = handicap_quarter_probs(matrix, -0.25)
    assert abs(sum(q.values()) - 1.0) < 1e-9
