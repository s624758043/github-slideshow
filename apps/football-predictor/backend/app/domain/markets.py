"""Derive 1X2 / totals / scores / handicap probs from a score matrix."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, lgamma, log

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


def markets_with_tail_mass(
    lambda_home: float,
    lambda_away: float,
    rho: float = -0.05,
    line: float = 0.0,
    tol: float = 1e-8,
) -> dict:
    """1x2, total bands and handicap from the score cells themselves.

    The leftover mass is reported as mass. It is not given to a proxy score.
    The loop stops when that leftover is below ``tol``. ``handicap_three_way_probs``
    is the older display path and still uses TailScoreProxy(9, 9).
    """
    width = 8
    assigned = None
    while width <= 60:
        home = _pmf(lambda_home, width)
        away = _pmf(lambda_away, width)
        box = sum(home) * sum(away)
        leftover = 1.0 - box
        if leftover <= tol:
            t00 = 1.0 - lambda_home * lambda_away * rho
            t01 = 1.0 + lambda_home * rho
            t10 = 1.0 + lambda_away * rho
            t11 = 1.0 - rho
            p00 = home[0] * away[0]
            p01 = home[0] * away[1] if width >= 1 else 0.0
            p10 = home[1] * away[0] if width >= 1 else 0.0
            p11 = home[1] * away[1] if width >= 1 else 0.0
            zeta = 1.0 + (t00 - 1.0) * p00 + (t01 - 1.0) * p01 + (t10 - 1.0) * p10 + (t11 - 1.0) * p11
            one = {"H": 0.0, "D": 0.0, "A": 0.0}
            bands = {"0-1": 0.0, "2-3": 0.0, "4+": 0.0}
            handicap = {"H": 0.0, "D": 0.0, "A": 0.0}
            for x, px in enumerate(home):
                for y, py in enumerate(away):
                    tau = 1.0
                    if x == 0 and y == 0:
                        tau = t00
                    elif x == 0 and y == 1:
                        tau = t01
                    elif x == 1 and y == 0:
                        tau = t10
                    elif x == 1 and y == 1:
                        tau = t11
                    p = tau * px * py / zeta
                    if x > y:
                        one["H"] += p
                    elif x < y:
                        one["A"] += p
                    else:
                        one["D"] += p
                    total = x + y
                    if total <= 1:
                        bands["0-1"] += p
                    elif total <= 3:
                        bands["2-3"] += p
                    else:
                        bands["4+"] += p
                    margin = (x - y) + line
                    if margin > 1e-9:
                        handicap["H"] += p
                    elif margin < -1e-9:
                        handicap["A"] += p
                    else:
                        handicap["D"] += p
            assigned = {
                "one_x_two": one,
                "total_bands": bands,
                "handicap": handicap,
                "unassigned_tail_mass": float(leftover),
                "width": width,
                "tail_is_a_score": False,
                "proxy": "not used; TailScoreProxy(9, 9) stays on handicap_three_way_probs only",
            }
            break
        width += 4
    if assigned is None:
        raise RuntimeError(f"score mass did not converge by width 60 at tol {tol}")
    return assigned


def _pmf(lam: float, limit: int) -> list[float]:
    lam = max(lam, 1e-12)
    return [exp(-lam + k * log(lam) - lgamma(k + 1)) for k in range(limit + 1)]


def handicap_quarter_probs(matrix: ScoreMatrix, line: float) -> dict[str, float]:
    probs = {o.value: 0.0 for o in QuarterOutcome}
    for x, y, p in matrix.iter_cells():
        res = settle_handicap_quarter(x, y, line)
        probs[res.value] += p
    proxy = TailScoreProxy()
    tres = settle_handicap_quarter(proxy.home_goals, proxy.away_goals, line)
    probs[tres.value] += matrix.tail_prob
    return probs
