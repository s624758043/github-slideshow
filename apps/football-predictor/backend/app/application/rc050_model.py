"""Isolated RC model math. Nothing here is called by PredictMatch."""

from dataclasses import dataclass
from itertools import groupby
from math import exp, fsum

from app.application.predict import DEFAULT_PARAMS
from app.domain.htft import HTFT_KEYS, independent_htft
from app.domain.markets import one_x_two_from_matrix, total_goals_probs
from app.domain.poisson import build_dixon_coles_matrix, dixon_coles_tau
from app.domain.strength import (
    DAY_DECAY_HALF_LIFE, SEASON_WINDOW, MatchSample, build_weighted_prekick_index,
    canonical_season_name, day_decay_weight, estimate_league_priors, expected_goals,
    open_seasons,
)

from app.application.rc050_inputs import clock, day, label


@dataclass(frozen=True)
class EloConfig:
    k: int = 20
    home_points: int = 60
    gamma: float = 1.0
    draw_slope: float = 0.80


CONFIGS = (
    ("production_baseline", EloConfig()),
    ("shadow_elo_k25", EloConfig(k=25)),
    ("shadow_elo_k30", EloConfig(k=30)),
    ("shadow_elo_slope060", EloConfig(draw_slope=0.60)),
    ("shadow_elo_slope050", EloConfig(draw_slope=0.50)),
)


def _share(home, away, points):
    return 1.0 / (1.0 + 10 ** (-((home + points - away) / 400.0)))


def _elo(fixture, rows):
    """Replay proven publication times; simultaneous events share the pre-batch state."""
    def published(row):
        return max(clock(row["completed_at"]), clock(row["available_at"]))

    ordered = sorted(rows, key=lambda row: (published(row), row["season_id"], row["source_match_id"]))
    by_k = {}
    for k, points, gamma in sorted({(cfg.k, cfg.home_points, cfg.gamma) for _, cfg in CONFIGS}):
        if gamma != 1.0:  # season regression is not in this locked RC experiment
            raise ValueError("UNSUPPORTED_ELO_SEASON_REGRESSION")
        state = {}
        for _, group in groupby(ordered, key=published):
            deltas = {}
            for row in group:
                h, a = row["home_team_id"], row["away_team_id"]
                expected = _share(state.get(h, 1500.0), state.get(a, 1500.0), points)
                actual = {"H": 1.0, "D": 0.5, "A": 0.0}[label(row["ft_home"], row["ft_away"])]
                change = k * (actual - expected)
                deltas.setdefault(h, []).append(change)
                deltas.setdefault(a, []).append(-change)
            for team, changes in deltas.items():
                state[team] = state.get(team, 1500.0) + fsum(changes)
        by_k[k, points, gamma] = state
    base = 0.28 if len(rows) < 30 else min(0.40, max(
        0.15, sum(r["ft_home"] == r["ft_away"] for r in rows) / len(rows)
    ))
    result = {}
    for name, cfg in CONFIGS:
        state = by_k[cfg.k, cfg.home_points, cfg.gamma]
        home, away = state[fixture["home_team_id"]], state[fixture["away_team_id"]]
        delta = (home + cfg.home_points - away) / 400.0
        share = _share(home, away, cfg.home_points)
        draw = min(0.40, max(0.05, base * exp(-abs(delta) * cfg.draw_slope)))
        result[name] = {"H": (1 - draw) * share, "D": draw, "A": (1 - draw) * (1 - share)}
    return result


def _check_dc(lh, la, rho):
    # Production clamps negative cells; RC declines the affected distribution.
    # Never substitute rho=0 and silently change the reference model.
    if any(dixon_coles_tau(i, j, lh, la, rho) <= 0 for i in (0, 1) for j in (0, 1)):
        raise ValueError("INFEASIBLE_FIXED_RHO")


def _nine(lh, la, ah, aa, rho, multipliers):
    def grid(x, y):
        x, y = max(x, 1e-6), max(y, 1e-6)
        _check_dc(x, y, rho)
        return build_dixon_coles_matrix(x, y, rho=rho, max_goals=6, compute_max=6).grid

    ht = grid(ah * lh, aa * la)
    sh = {s: grid((1 - ah) * lh * h, (1 - aa) * la * a)
          for s, (h, a) in multipliers.items()}
    probs = dict.fromkeys(HTFT_KEYS, 0.0)
    for h in range(7):
        for a in range(7):
            state = label(h, a)
            for i in range(7):
                for j in range(7):
                    probs[state + label(h + i, a + j)] += float(ht[h, a] * sh[state][i, j])
    total = sum(probs.values())
    return {k: v / total for k, v in probs.items()}


def calculate(fixture, admitted_history):
    """Compute on one frozen input. Calendar DC policy and strict Elo policy are distinct."""
    target_day = day(fixture["match_date"])
    team_h, team_a = fixture["home_team_id"], fixture["away_team_id"]
    # The runner has already enforced absolute information times. The true 0.4.4
    # calendar restriction remains an additional filter for DC and single alpha.
    before = sorted(
        (r for r in admitted_history if day(r["match_date"]) < target_day),
        key=lambda r: (r["match_date"], r["source_match_id"]),
    )
    ht_rows = [r for r in before if r["ht_home"] is not None and r["ht_away"] is not None]
    weights = [day_decay_weight((target_day - day(r["match_date"])).days) for r in ht_rows]
    weight_sum = fsum(weights)
    ht_ft = sum(r["ft_home"] + r["ft_away"] for r in ht_rows)
    ht_reason = (
        "HISTORICAL_HT_MISSING" if not ht_rows else
        "HISTORICAL_HT_INSUFFICIENT" if len(ht_rows) < DEFAULT_PARAMS["min_ht_samples"] else
        "HISTORICAL_HT_ZERO_TOTAL" if not ht_ft else None
    )
    coverage = {
        "historical_ht_available": bool(ht_rows),
        "historical_ht_raw_count": len(ht_rows),
        "historical_ht_weight_sum": weight_sum,
        "historical_ht_kish_count": weight_sum ** 2 / fsum(w * w for w in weights) if weights else 0.0,
        "coverage_status": "HISTORY_READY" if ht_reason is None else "HISTORY_UNAVAILABLE",
        "coverage_failure_reason": ht_reason,
    }
    out = dict(elo=None, dc=None, lambdas=None, total_intervals=None, htft=None,
               coverage=coverage, prediction_failure_reason=None, htft_experiment_failures={})
    if len(before) < DEFAULT_PARAMS["min_league_matches"]:
        out["prediction_failure_reason"] = "LEAGUE_FT_INSUFFICIENT"
        return out
    if any(sum(t in (r["home_team_id"], r["away_team_id"]) for r in before)
           < DEFAULT_PARAMS["min_venue_samples"] for t in (team_h, team_a)):
        out["prediction_failure_reason"] = "TEAM_FT_INSUFFICIENT"
        return out

    def season(r):
        return canonical_season_name(fixture.get("league_code", fixture["league_id"]), r["season_id"])

    window = open_seasons([(season(r), r["match_date"]) for r in [*before, fixture]],
                          fixture["match_date"], SEASON_WINDOW)
    weighted = [(r, day_decay_weight((target_day - day(r["match_date"])).days, DAY_DECAY_HALF_LIFE))
                for r in before if season(r) in window]
    priors = estimate_league_priors([(r["ft_home"], r["ft_away"]) for r, _ in weighted],
                                    [w for _, w in weighted])

    def index(team, side):
        samples, team_weights = [], []
        for row, w in weighted:
            if team == row["home_team_id"]:
                samples.append(MatchSample(row["ft_home"], row["ft_away"], "home"))
            elif team == row["away_team_id"]:
                samples.append(MatchSample(row["ft_away"], row["ft_home"], "away"))
            else:
                continue
            team_weights.append(w)
        return build_weighted_prekick_index(team, side, samples, team_weights, league_mu=priors.mu,
                                            poisson_k=DEFAULT_PARAMS["poisson_k"])

    lh, la = expected_goals(index(team_h, "home"), index(team_a, "away"),
                            league_home=priors.home_gpg, league_away=priors.away_gpg,
                            attack_contrast=DEFAULT_PARAMS["attack_contrast"])
    rho = DEFAULT_PARAMS["rho"]
    try:
        _check_dc(lh, la, rho)
    except ValueError as exc:
        out["prediction_failure_reason"] = str(exc)
        return out
    matrix = build_dixon_coles_matrix(lh, la, rho=rho, max_goals=DEFAULT_PARAMS["max_goals"],
                                      compute_max=DEFAULT_PARAMS["compute_max"])
    ox = one_x_two_from_matrix(matrix)
    totals = total_goals_probs(matrix)
    out.update(
        elo=_elo(fixture, admitted_history),
        dc={"H": ox.home, "D": ox.draw, "A": ox.away}, lambdas={"home": lh, "away": la},
        total_intervals={"0-1": totals["0"] + totals["1"], "2-3": totals["2"] + totals["3"],
                         "4+": sum(v for k, v in totals.items() if k not in ("0", "1", "2", "3"))},
    )
    if ht_reason:
        return out

    def alpha(a, b):
        return min(0.60, max(0.30, a / b))

    ht_h, ht_a = (sum(r[key] for r in ht_rows) for key in ("ht_home", "ht_away"))
    ft_h, ft_a = (sum(r[key] for r in ht_rows) for key in ("ft_home", "ft_away"))
    shared = alpha(ht_h + ht_a, ht_ft)
    state_mult = {"H": (0.90, 1.10), "D": (1.0, 1.0), "A": (1.10, 0.90)}

    def single():
        _check_dc(lh * shared, la * shared, rho)
        for h, a in state_mult.values():
            _check_dc(lh * (1 - shared) * h, la * (1 - shared) * a, rho)
        return independent_htft(lh, la, rho=rho, alpha_ht=shared).probs

    out["htft"] = {}
    for name, evaluate in {
        "single_alpha": single,
        "dual_alpha": lambda: _nine(lh, la, alpha(ht_h, ft_h), alpha(ht_a, ft_a), rho, state_mult),
        "independent_convolution": lambda: _nine(lh, la, shared, shared, 0.0,
                                                dict.fromkeys("HDA", (1.0, 1.0))),
    }.items():
        try:
            out["htft"][name] = evaluate()
        except ZeroDivisionError:
            out["htft_experiment_failures"][name] = "HISTORICAL_HT_ZERO_SIDE_TOTAL"
        except ValueError as exc:
            out["htft_experiment_failures"][name] = str(exc)
    return out
