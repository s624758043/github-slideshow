"""比分 ↔ 总进球 ↔ 1X2 严格同源；半全场全场边际与主矩阵可有差但有上限。"""

from __future__ import annotations

from app.domain.htft import independent_htft
from app.domain.markets import jc_correct_score_probs, one_x_two_from_matrix, total_goals_probs
from app.domain.poisson import build_dixon_coles_matrix


def _ft_from_htft(probs: dict[str, float]) -> dict[str, float]:
    return {
        "H": sum(v for k, v in probs.items() if k[1] == "H"),
        "D": sum(v for k, v in probs.items() if k[1] == "D"),
        "A": sum(v for k, v in probs.items() if k[1] == "A"),
    }


def test_score_totals_1x2_strictly_consistent() -> None:
    matrix = build_dixon_coles_matrix(2.2, 1.1, rho=-0.05, max_goals=8, compute_max=20)
    ox = one_x_two_from_matrix(matrix)
    scores = jc_correct_score_probs(matrix)
    totals = total_goals_probs(matrix)

    assert abs(sum(scores.values()) - 1.0) < 1e-9
    assert abs(sum(totals.values()) - 1.0) < 1e-9
    assert abs(ox.home + ox.draw + ox.away - 1.0) < 1e-9

    h = d = a = 0.0
    for k, v in scores.items():
        if k == "H_OTHER":
            h += v
        elif k == "D_OTHER":
            d += v
        elif k == "A_OTHER":
            a += v
        else:
            x, y = map(int, k.split("-"))
            if x > y:
                h += v
            elif x == y:
                d += v
            else:
                a += v
    assert abs(h - ox.home) < 1e-12
    assert abs(d - ox.draw) < 1e-12
    assert abs(a - ox.away) < 1e-12

    rebuilt = {str(i): 0.0 for i in range(7)}
    rebuilt["7+"] = 0.0
    n = matrix.full_grid.shape[0]
    for x in range(n):
        for y in range(n):
            tot = x + y
            key = "7+" if tot >= 7 else str(tot)
            rebuilt[key] += float(matrix.full_grid[x, y])
    for k in totals:
        assert abs(totals[k] - rebuilt[k]) < 1e-12, k


def test_htft_ft_marginal_within_bound_of_main_1x2() -> None:
    """半全场是独立半场+下半场模型：全场边际可与主矩阵有差，断言上限 1.5pp。"""
    cases = [(1.5, 1.2), (2.8, 1.1), (1.0, 2.4), (2.3, 1.9), (1.2, 1.5)]
    for lh, la in cases:
        matrix = build_dixon_coles_matrix(lh, la, rho=-0.05)
        ox = one_x_two_from_matrix(matrix)
        htft = independent_htft(lh, la, rho=-0.05, alpha_ht=0.45)
        ft = _ft_from_htft(htft.probs)
        main = {"H": ox.home, "D": ox.draw, "A": ox.away}
        for k in "HDA":
            gap = abs(main[k] - ft[k])
            assert gap < 0.015, f"λ=({lh},{la}) {k} gap={gap}"
