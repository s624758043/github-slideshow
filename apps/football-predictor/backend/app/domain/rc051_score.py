"""0.5.1 score grid.

Production 0.4.4 still settles the handicap tail with a 9-9 proxy. This module
classifies every computed score by its real margin and reports the leftover
mass as an upper bound instead of assigning it to one invented score.
"""

from __future__ import annotations

from math import exp, factorial

from app.domain.poisson import dixon_coles_tau
from app.domain.settlement import settle_handicap_three_way

TAIL_EPS = 1e-12
HARD_CAP = 80


def poisson_pmf(k: int, lam: float) -> float:
    if lam < 0:
        raise ValueError("lambda must be non-negative")
    if k < 0:
        return 0.0
    return exp(-lam) * (lam**k) / factorial(k)


def _tau(x: int, y: int, lh: float, la: float, rho: float) -> float:
    tau = dixon_coles_tau(x, y, lh, la, rho)
    return 0.0 if tau < 0.0 else tau


def score_cells(
    lambda_home: float,
    lambda_away: float,
    *,
    rho: float,
    eps: float = TAIL_EPS,
) -> tuple[dict[tuple[int, int], float], float, int]:
    """Return classified cells, omitted-mass upper bound, and the grid limit.

    Dixon-Coles changes only the four low scores. Their extra mass is the
    normaliser. Cells outside the grid stay in the omitted bound.
    """
    delta = 0.0
    for x, y in ((0, 0), (0, 1), (1, 0), (1, 1)):
        delta += (_tau(x, y, lambda_home, lambda_away, rho) - 1.0) * (
            poisson_pmf(x, lambda_home) * poisson_pmf(y, lambda_away)
        )
    normaliser = 1.0 + delta
    if normaliser <= 0.0:
        raise ValueError("INFEASIBLE_SCORE_MASS")

    limit = 8
    cells: dict[tuple[int, int], float] = {}
    omitted = 1.0
    while limit <= HARD_CAP:
        cells = {}
        covered = 0.0
        for x in range(limit + 1):
            px = poisson_pmf(x, lambda_home)
            for y in range(limit + 1):
                probability = (
                    _tau(x, y, lambda_home, lambda_away, rho)
                    * px
                    * poisson_pmf(y, lambda_away)
                    / normaliser
                )
                cells[(x, y)] = probability
                covered += probability
        omitted = max(0.0, 1.0 - covered)
        if omitted <= eps:
            break
        limit += 4
    return cells, omitted, limit


def outcome_probs(cells: dict[tuple[int, int], float]) -> dict[str, float]:
    home = draw = away = 0.0
    for (x, y), probability in cells.items():
        if x > y:
            home += probability
        elif x == y:
            draw += probability
        else:
            away += probability
    return {"H": home, "D": draw, "A": away}


def total_buckets(cells: dict[tuple[int, int], float], omitted: float) -> dict[str, float]:
    buckets = {str(k): 0.0 for k in range(7)}
    buckets["7+"] = omitted if omitted else 0.0
    for (x, y), probability in cells.items():
        total = x + y
        if total >= 7:
            buckets["7+"] += probability
        else:
            buckets[str(total)] += probability
    return buckets


def handicap_from_cells(
    cells: dict[tuple[int, int], float], line: float
) -> dict[str, float]:
    probs = {"H": 0.0, "D": 0.0, "A": 0.0}
    for (x, y), probability in cells.items():
        if probability < 0.0:
            raise ValueError("NEGATIVE_SCORE_PROBABILITY")
        probs[settle_handicap_three_way(x, y, line).value] += probability
    return probs


def ranked_scores(cells: dict[tuple[int, int], float], limit: int = 5) -> list[dict]:
    ordered = sorted(cells.items(), key=lambda item: (-item[1], item[0]))
    return [
        {"home": x, "away": y, "probability": probability}
        for (x, y), probability in ordered[:limit]
    ]
