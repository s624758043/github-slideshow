"""Score and total-goals output for the production Poisson model.

The Poisson cell probabilities are not rescaled to look more even.
The max cell is the largest cell in the grid, not a recommended score.
Negative binomial uses the marginal dispersion fitted on the audited main
table. It is reported beside Poisson and does not replace it.

Fit, read-only, matches_master.csv, 23225 completed matches,
match_date 2025-01-01 through 2026-12-06, none of the 261207 matches:
  home mean 1.489774, sample var/mean 1.064665, NB2 alpha 0.04340588343030442
  away mean 1.210118, sample var/mean 1.068775, NB2 alpha 0.056833109245061283
  total var/mean 1.028866
  within-team var/mean (at least 10 matches) home 0.956636, away 0.969182
Conditional on a team, variance is not above the mean. The marginal alphas
already include differences between teams, so they are not a thicker tail
on top of a match λ. They are still the var>mean fit the full table identifies.
"""

from __future__ import annotations

import math

GRID = 18
TOP_N = 8
CLUSTER = ("1-1", "1-0", "2-1")
ALPHA_HOME = 0.04340588343030442
ALPHA_AWAY = 0.056833109245061283

DISPERSION = {
    "table_n": 23225,
    "match_date_min": "2025-01-01",
    "match_date_max": "2026-12-06",
    "var_mean_home": 1.064665,
    "var_mean_away": 1.068775,
    "var_mean_total": 1.028866,
    "within_team_var_mean_home": 0.956636,
    "within_team_var_mean_away": 0.969182,
    "alpha_home": ALPHA_HOME,
    "alpha_away": ALPHA_AWAY,
    "family": "NB2",
    "conditional_variance_exceeds_mean": False,
}

NOTE = (
    "最大格是整张分布里概率最高的一格，不是推荐比分。"
    "全表进球方差/均值接近 1，队内方差不大于均值。"
    "负二项用全表边际离散，和独立泊松并排，不替换泊松概率。"
)


def _nb_pmf(k: int, mu: float, alpha: float) -> float:
    if mu <= 0:
        return 1.0 if k == 0 else 0.0
    if alpha <= 1e-12:
        return math.exp(-mu + k * math.log(mu) - math.lgamma(k + 1))
    r = 1.0 / alpha
    return math.exp(
        math.lgamma(k + r)
        - math.lgamma(k + 1)
        - math.lgamma(r)
        + r * math.log(r / (r + mu))
        + k * math.log(mu / (r + mu))
    )


def _count_row(mu: float, alpha: float, size: int = GRID) -> tuple[list[float], float]:
    if alpha <= 1e-12:
        probs = [0.0] * size
        probs[0] = math.exp(-mu)
        for index in range(1, size):
            probs[index] = probs[index - 1] * mu / index
        return probs, 1.0 - sum(probs)
    probs = [_nb_pmf(k, mu, alpha) for k in range(size)]
    return probs, max(0.0, 1.0 - sum(probs))


def _joint(lambda_home: float, lambda_away: float, alpha_home: float, alpha_away: float) -> dict:
    """Same 0..8 grid, 7+ total bucket and tail rule as poisson_model.score_distribution."""
    home_probs, home_rest = _count_row(lambda_home, alpha_home)
    away_probs, away_rest = _count_row(lambda_away, alpha_away)
    cells = [[0.0 for _ in range(9)] for _ in range(9)]
    tail = 0.0
    home_win = draw = away_win = 0.0
    totals = [0.0] * 8
    integer = [0.0] * (GRID * 2)
    for home_goals, home_p in enumerate(home_probs):
        for away_goals, away_p in enumerate(away_probs):
            probability = home_p * away_p
            total_goals = home_goals + away_goals
            if total_goals < len(integer):
                integer[total_goals] += probability
            if total_goals >= 7:
                totals[7] += probability
            else:
                totals[total_goals] += probability
            if home_goals > away_goals:
                home_win += probability
            elif home_goals == away_goals:
                draw += probability
            else:
                away_win += probability
            if home_goals <= 8 and away_goals <= 8:
                cells[home_goals][away_goals] = probability
            else:
                tail += probability
    rest = home_rest + away_rest - home_rest * away_rest
    if rest > 1e-8:
        tail += rest
        totals[7] += rest
        integer.append(rest)
    mass = home_win + draw + away_win + rest
    if mass <= 0:
        raise RuntimeError("score distribution has no mass")
    for home_goals in range(9):
        for away_goals in range(9):
            cells[home_goals][away_goals] /= mass
    return {
        "cells": cells,
        "tail": tail / mass,
        "total_goals": [item / mass for item in totals],
        "integer": [item / mass for item in integer],
        "lambda_home": lambda_home,
        "lambda_away": lambda_away,
    }


def _view(dist: dict, *, integer: list[float] | None = None) -> dict:
    ranked = []
    for home_goals, row in enumerate(dist["cells"]):
        for away_goals, probability in enumerate(row):
            ranked.append((probability, f"{home_goals}-{away_goals}"))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    top = [{"score": score, "probability": probability} for probability, score in ranked[:TOP_N]]
    max_p, max_score = ranked[0]
    second_p, second_score = ranked[1]
    totals = dist["total_goals"]
    p_values = [totals[k] for k in range(5)]
    p5 = sum(totals[5:])
    buckets = {str(k): p_values[k] for k in range(5)}
    buckets["5+"] = p5
    if integer is None:
        # 0..6 are single counts; 7+ stays a bucket and is not a mode by itself.
        mode = max(range(7), key=lambda index: totals[index])
        mode_probability = totals[mode]
    else:
        mode = max(range(len(integer)), key=lambda index: integer[index])
        mode_probability = integer[mode]
    band_01 = buckets["0"] + buckets["1"]
    band_23 = buckets["2"] + buckets["3"]
    return {
        "top_cells": top,
        "max_cell": {"score": max_score, "probability": max_p},
        "second_cell": {"score": second_score, "probability": second_p},
        "gap_percentage_points": (max_p - second_p) * 100.0,
        "max_cell_in_1_1_1_0_2_1": max_score in CLUSTER,
        "total_goals": {
            "p": buckets,
            "band_0_1": band_01,
            "band_2_3": band_23,
            "band_4_plus": 1.0 - band_01 - band_23,
            "expectation": dist["lambda_home"] + dist["lambda_away"],
            "expectation_7plus_as_7": sum(k * totals[k] for k in range(7)) + 7.0 * totals[7],
            "mode": mode,
            "mode_probability": mode_probability,
        },
    }


def build_published(dist: dict, *, family: str = "poisson") -> dict:
    """Full score board and total-goals tail. Does not alter dist cells."""
    poisson_view = _view(dist, integer=dist.get("integer")) if family == "poisson" else None
    if poisson_view is None:
        poisson_joint = _joint(dist["lambda_home"], dist["lambda_away"], 0.0, 0.0)
        poisson_view = _view(poisson_joint, integer=poisson_joint["integer"])
    nb_joint = _joint(dist["lambda_home"], dist["lambda_away"], ALPHA_HOME, ALPHA_AWAY)
    nb_view = _view(nb_joint, integer=nb_joint["integer"])
    source_view = _view(dist) if family != "poisson" else poisson_view
    return {
        "role": "score_and_total_goals",
        "max_cell_is_not_a_recommendation": True,
        "note": NOTE,
        "source_family": family,
        "source": source_view,
        "poisson": poisson_view,
        "negative_binomial": {
            "family": "NB2",
            "replaces_poisson": False,
            "alpha_home": ALPHA_HOME,
            "alpha_away": ALPHA_AWAY,
            **nb_view,
        },
        "dispersion": DISPERSION,
        "max_cell_left_cluster": not nb_view["max_cell_in_1_1_1_0_2_1"],
    }


def attach_published(dist: dict, *, family: str = "poisson") -> dict:
    dist["published"] = build_published(dist, family=family)
    return dist


def publish(lambda_home: float, lambda_away: float) -> dict:
    """Independent Poisson board plus the marginal negative binomial, from λ only."""
    return build_published(_joint(lambda_home, lambda_away, 0.0, 0.0), family="poisson")
