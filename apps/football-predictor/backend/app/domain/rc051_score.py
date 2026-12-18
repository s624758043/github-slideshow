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
GRID_START = 8
GRID_STEP = 4
LOW_SCORES = ((0, 0), (0, 1), (1, 0), (1, 1))
# rho=-0.05 makes tau(0,1)=1+lambda_home*rho and tau(1,0)=1+lambda_away*rho.
# Both stay non-negative only while each lambda is at most -1/rho = 20.
RHO_BASELINE = -0.05


class ScoreStatusError(ValueError):
    """A score matrix that must not be published as a complete probability."""

    def __init__(self, status: str, *, omitted: float | None, grid_limit: int | None, detail: dict):
        super().__init__(status)
        self.status = status
        self.omitted = omitted
        self.grid_limit = grid_limit
        self.detail = detail


def poisson_pmf(k: int, lam: float) -> float:
    if lam < 0:
        raise ValueError("lambda must be non-negative")
    if k < 0:
        return 0.0
    return exp(-lam) * (lam**k) / factorial(k)


def tau_report(lambda_home: float, lambda_away: float, rho: float) -> dict:
    """Exact Dixon-Coles factors. Negative values are reported, never clipped."""
    factors = {
        f"{x}-{y}": dixon_coles_tau(x, y, lambda_home, lambda_away, rho)
        for x, y in LOW_SCORES
    }
    return {
        "rho": rho,
        "lambda_home": lambda_home,
        "lambda_away": lambda_away,
        "tau": factors,
        "non_negative": all(value >= 0.0 for value in factors.values()),
        "baseline_rho": RHO_BASELINE,
        "baseline_lambda_max": -1.0 / RHO_BASELINE,
    }


def _require_domain(lambda_home: float, lambda_away: float, rho: float) -> dict:
    if lambda_home < 0 or lambda_away < 0:
        raise ValueError("lambda must be non-negative")
    report = tau_report(lambda_home, lambda_away, rho)
    if report["non_negative"]:
        return report
    negative = {key: value for key, value in report["tau"].items() if value < 0.0}
    raise ScoreStatusError(
        "MODEL_OUT_OF_DOMAIN",
        omitted=None,
        grid_limit=None,
        detail={
            "reason": "NEGATIVE_TAU",
            "negative_tau": negative,
            "tau": report["tau"],
            "rho": rho,
            "lambda_home": lambda_home,
            "lambda_away": lambda_away,
            "published": False,
        },
    )


def _fill(
    limit: int, lambda_home: float, lambda_away: float, rho: float, normaliser: float
) -> tuple[dict[tuple[int, int], float], float]:
    cells: dict[tuple[int, int], float] = {}
    covered = 0.0
    for x in range(limit + 1):
        px = poisson_pmf(x, lambda_home)
        for y in range(limit + 1):
            probability = (
                dixon_coles_tau(x, y, lambda_home, lambda_away, rho)
                * px
                * poisson_pmf(y, lambda_away)
                / normaliser
            )
            cells[(x, y)] = probability
            covered += probability
    return cells, covered


def score_cells(
    lambda_home: float,
    lambda_away: float,
    *,
    rho: float,
    eps: float = TAIL_EPS,
) -> tuple[dict[tuple[int, int], float], float, int]:
    """Return classified cells, omitted-mass upper bound, and the actual grid limit.

    The limit is the largest score index present in the matrix. Reaching the
    hard cap without meeting eps raises ScoreStatusError and publishes nothing.
    Dixon-Coles mass is not renormalised onto the finite grid.
    """
    report = _require_domain(lambda_home, lambda_away, rho)
    delta = 0.0
    for x, y in LOW_SCORES:
        delta += (report["tau"][f"{x}-{y}"] - 1.0) * (
            poisson_pmf(x, lambda_home) * poisson_pmf(y, lambda_away)
        )
    normaliser = 1.0 + delta
    if normaliser <= 0.0:
        raise ScoreStatusError(
            "MODEL_OUT_OF_DOMAIN",
            omitted=None,
            grid_limit=None,
            detail={"reason": "INFEASIBLE_SCORE_MASS", "normaliser": normaliser, "published": False},
        )

    limit = GRID_START
    while True:
        cells, covered = _fill(limit, lambda_home, lambda_away, rho, normaliser)
        omitted = max(0.0, 1.0 - covered)
        if omitted <= eps:
            return cells, omitted, limit
        if limit >= HARD_CAP:
            raise ScoreStatusError(
                "INSUFFICIENT_PRECISION",
                omitted=omitted,
                grid_limit=limit,
                detail={
                    "eps": eps,
                    "hard_cap": HARD_CAP,
                    "covered": covered,
                    "published": False,
                },
            )
        limit += GRID_STEP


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
