"""Derive 1X2 / totals / scores / handicap probs from a score matrix."""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.poisson import ScoreMatrix
from app.domain.settlement import (
    QuarterOutcome,
    TailScoreProxy,
    is_quarter_line,
    settle_handicap_quarter,
    settle_handicap_three_way,
)


@dataclass(frozen=True)
class OneXTwo:
    home: float
    draw: float
    away: float

    def sum(self) -> float:
        return self.home + self.draw + self.away


def one_x_two_from_matrix(matrix: ScoreMatrix) -> OneXTwo:
    """Use full_grid so probabilities include high scores; sum ≈ 1."""
    h = d = a = 0.0
    n = matrix.full_grid.shape[0]
    for x in range(n):
        for y in range(n):
            p = float(matrix.full_grid[x, y])
            if x > y:
                h += p
            elif x == y:
                d += p
            else:
                a += p
    return OneXTwo(home=h, draw=d, away=a)


def temperature_scale_1x2(probs: dict[str, float], temperature: float) -> dict[str, float]:
    """Three-way temperature scaling. Only rescales 1X2; never touches the score grid."""
    if temperature <= 0:
        raise ValueError("temperature must be > 0")
    if temperature == 1.0:
        return dict(probs)
    powered = {k: max(v, 1e-12) ** (1.0 / temperature) for k, v in probs.items()}
    s = sum(powered.values())
    return {k: v / s for k, v in powered.items()}


def score_probs(matrix: ScoreMatrix) -> dict[str, float]:
    out = {f"{i}-{j}": float(matrix.grid[i, j]) for i in range(matrix.max_goals + 1) for j in range(matrix.max_goals + 1)}
    out["other"] = float(matrix.tail_prob)
    return out


JC_SCORE_HOME = ("1-0", "2-0", "2-1", "3-0", "3-1", "3-2", "4-0", "4-1", "4-2", "5-0", "5-1", "5-2")
JC_SCORE_DRAW = ("0-0", "1-1", "2-2", "3-3")
JC_SCORE_AWAY = ("0-1", "0-2", "1-2", "0-3", "1-3", "2-3", "0-4", "1-4", "2-4", "0-5", "1-5", "2-5")
JC_SCORE_OTHER = {"H": "H_OTHER", "D": "D_OTHER", "A": "A_OTHER"}
JC_SCORE_KEYS = (
    JC_SCORE_HOME + ("H_OTHER",) + JC_SCORE_DRAW + ("D_OTHER",) + JC_SCORE_AWAY + ("A_OTHER",)
)
JC_TOTAL_GOALS_KEYS = ("0", "1", "2", "3", "4", "5", "6", "7+")


def jc_correct_score_probs(matrix: ScoreMatrix) -> dict[str, float]:
    """竞彩比分 31 项：12 主胜 + 胜其他、4 平 + 平其他、12 客胜 + 负其他（全网格，和≈1）。"""
    listed = set(JC_SCORE_HOME + JC_SCORE_DRAW + JC_SCORE_AWAY)
    out = {k: 0.0 for k in JC_SCORE_KEYS}
    n = matrix.full_grid.shape[0]
    for x in range(n):
        for y in range(n):
            p = float(matrix.full_grid[x, y])
            key = f"{x}-{y}"
            if key in listed:
                out[key] += p
            else:
                out[JC_SCORE_OTHER["H" if x > y else "A" if x < y else "D"]] += p
    return out


def total_goals_probs(matrix: ScoreMatrix, *, max_bucket: int = 7) -> dict[str, float]:
    """竞彩总进球：0,1,2,3,4,5,6,7+。"""
    buckets = {str(k): 0.0 for k in range(max_bucket)}
    buckets[f"{max_bucket}+"] = 0.0
    n = matrix.full_grid.shape[0]
    for x in range(n):
        for y in range(n):
            p = float(matrix.full_grid[x, y])
            tot = x + y
            if tot >= max_bucket:
                buckets[f"{max_bucket}+"] += p
            else:
                buckets[str(tot)] += p
    return buckets


def handicap_three_way_probs(
    matrix: ScoreMatrix, line: float, *, tail_proxy: TailScoreProxy | None = None
) -> dict[str, float]:
    """Integer / half lines. Uses 0..max_goals grid + TailScoreProxy for residual.

    Unlike 1X2 / totals / correct score (which use full_grid), handicap settles the
    truncated 0..max_goals cells then assigns the whole tail mass to the proxy score
    (default 9-9). On a -1 line that proxy settles as lose, so high-λ matches bias
    slightly toward handicap-away vs a pure full_grid sum (~0.1–0.3pp). Documented.
    """
    if is_quarter_line(line):
        raise ValueError("use handicap_quarter_probs for quarter lines")
    proxy = tail_proxy or TailScoreProxy()
    probs = {"H": 0.0, "D": 0.0, "A": 0.0}
    for x, y, p in matrix.iter_cells():
        res = settle_handicap_three_way(x, y, line)
        probs[res.value] += p
    # Tail contribution via explicit proxy
    tres = settle_handicap_three_way(proxy.home_goals, proxy.away_goals, line)
    probs[tres.value] += matrix.tail_prob
    return probs


def handicap_quarter_probs(matrix: ScoreMatrix, line: float) -> dict[str, float]:
    probs = {o.value: 0.0 for o in QuarterOutcome}
    for x, y, p in matrix.iter_cells():
        res = settle_handicap_quarter(x, y, line)
        probs[res.value] += p
    proxy = TailScoreProxy()
    tres = settle_handicap_quarter(proxy.home_goals, proxy.away_goals, line)
    probs[tres.value] += matrix.tail_prob
    return probs
