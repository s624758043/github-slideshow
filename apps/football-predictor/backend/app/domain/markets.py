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


def score_probs(matrix: ScoreMatrix) -> dict[str, float]:
    out = {f"{i}-{j}": float(matrix.grid[i, j]) for i in range(matrix.max_goals + 1) for j in range(matrix.max_goals + 1)}
    out["other"] = float(matrix.tail_prob)
    return out


def total_goals_probs(matrix: ScoreMatrix, *, max_bucket: int = 6) -> dict[str, float]:
    """JC-style: 0,1,2,3,4,5,6+."""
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
    """Integer / half lines. HC-09/10: include grid + tail proxy."""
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
