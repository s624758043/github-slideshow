"""0.5.1 three-model forecast.

Poisson, Dixon-Coles and Elo are computed and stored separately. Nothing here
averages them, and the five Elo arms do not vote. The 0.4.4 production path
and the 0.5.0 protocol files are not used as a place to write results.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import groupby
from math import exp, fsum

from app.application.predict import DEFAULT_PARAMS
from app.application.rc050_config import load_config
from app.application.rc050_inputs import clock
from app.application.rc050_model import _share
from app.domain.htft import independent_htft
from app.domain.rc051_score import (
    handicap_from_cells,
    outcome_probs,
    ranked_scores,
    score_cells,
    total_buckets,
)
from app.domain.strength import (
    DAY_DECAY_HALF_LIFE,
    SEASON_WINDOW,
    MatchSample,
    build_weighted_prekick_index,
    day_decay_weight,
    estimate_league_priors,
    expected_goals,
    open_seasons,
)

VERSION = "0.5.1"
SIGNIFICANT_GAP = 0.15
KAPPA_GRID = (5, 10, 15, 20)
REQUIRED_ROW = (
    "source_name",
    "competition_id",
    "season_id",
    "source_match_id",
    "home_team_id",
    "away_team_id",
    "match_date",
    "ft_home",
    "ft_away",
)


def _direction(probs: dict[str, float]) -> str:
    return max(("H", "D", "A"), key=lambda key: (probs[key], key))


def _gap(models: list[dict[str, float]]) -> tuple[float, str]:
    widest = 0.0
    outcome = "H"
    for key in ("H", "D", "A"):
        values = [model[key] for model in models]
        width = max(values) - min(values)
        if width > widest:
            widest = width
            outcome = key
    return widest, outcome


def comparison_label(poisson, dixon, elo) -> dict:
    """Descriptive only. The label is not a probability and is not a vote."""
    present = [item for item in (poisson, dixon, elo) if item is not None]
    if len(present) < 3:
        return {
            "label": "LOW_CONFIDENCE",
            "directions": {},
            "max_probability_gap": None,
            "gap_outcome": None,
            "note": "one or more models have no probability",
        }
    directions = {
        "poisson": _direction(poisson),
        "dixon_coles": _direction(dixon),
        "elo": _direction(elo),
    }
    gap, outcome = _gap([poisson, dixon, elo])
    unique = set(directions.values())
    if len(unique) == 1 and gap < SIGNIFICANT_GAP:
        label = "MODEL_CONSENSUS"
    elif len(unique) == 1:
        label = "MODEL_DIVERGENCE"
    elif len(unique) == 2:
        label = "PARTIAL_DIVERGENCE"
    else:
        label = "MODEL_DIVERGENCE"
    return {
        "label": label,
        "directions": directions,
        "max_probability_gap": gap,
        "gap_outcome": outcome,
        "note": "label does not change any model probability",
    }


def _require(row: dict) -> None:
    missing = [field for field in REQUIRED_ROW if row.get(field) in (None, "")]
    if missing:
        raise ValueError("MISSING_" + "_".join(field.upper() for field in missing))


def _before_kick(row: dict, kickoff: str | None) -> bool:
    if not kickoff or not row.get("completed_at") or not row.get("available_at"):
        return True
    kick = clock(kickoff)
    return clock(row["completed_at"]) < kick and clock(row["available_at"]) < kick


def admit_history(fixture: dict, history: list[dict]) -> tuple[list[dict], dict]:
    """Same competition and source, strictly earlier match day, no invented clocks."""
    _require(fixture)
    admitted = []
    clocks_missing = False
    for row in history:
        _require(row)
        if row["source_name"] != fixture["source_name"]:
            continue
        if row["competition_id"] != fixture["competition_id"]:
            continue
        if row["match_date"] >= fixture["match_date"]:
            continue
        if not _before_kick(row, fixture.get("kickoff_at")):
            continue
        if not row.get("completed_at") or not row.get("available_at"):
            clocks_missing = True
        admitted.append(row)
    seasons = open_seasons(
        [(row["season_id"], row["match_date"]) for row in [*admitted, fixture]],
        fixture["match_date"],
        SEASON_WINDOW,
    )
    window = [row for row in admitted if row["season_id"] in seasons]
    return window, {
        "season_window": list(seasons),
        "season_count": len(seasons),
        "time_evidence": "insufficient" if clocks_missing or not fixture.get("kickoff_at") else "clocks_checked",
        "history_rows": len(window),
    }


def _weights(rows: list[dict], target_day: str) -> list[float]:
    from datetime import date

    target = date.fromisoformat(target_day)
    weights = []
    for row in rows:
        gap = (target - date.fromisoformat(row["match_date"])).days
        if gap < 1:
            raise ValueError("HISTORY_NOT_STRICTLY_EARLIER")
        weights.append(day_decay_weight(gap, DAY_DECAY_HALF_LIFE))
    return weights


def _team_view(rows, weights, team_id: str, side: str, kappa: float):
    samples = []
    team_weights = []
    home_samples = away_samples = 0
    for row, weight in zip(rows, weights):
        if row["home_team_id"] == team_id:
            samples.append(MatchSample(int(row["ft_home"]), int(row["ft_away"]), "home"))
            team_weights.append(weight)
            home_samples += 1
        elif row["away_team_id"] == team_id:
            samples.append(MatchSample(int(row["ft_away"]), int(row["ft_home"]), "away"))
            team_weights.append(weight)
            away_samples += 1
    priors_mu = 1.0
    index = build_weighted_prekick_index(
        team_id, side, samples, team_weights, league_mu=priors_mu, poisson_k=kappa
    )
    return index, {
        "matches": len(samples),
        "weight_sum": sum(team_weights),
        "home_samples": home_samples,
        "away_samples": away_samples,
        "attack_raw": index.attack_raw,
        "defense_raw": index.defense_raw,
        "attack": index.attack_index,
        "defense": index.defense_index,
    }


def _matrix_view(lambda_home: float, lambda_away: float, rho: float, line: float | None) -> dict:
    cells, omitted, limit = score_cells(lambda_home, lambda_away, rho=rho)
    ranked = ranked_scores(cells)
    view = {
        "lambda_home": lambda_home,
        "lambda_away": lambda_away,
        "rho": rho,
        "one_x_two": outcome_probs(cells),
        "totals": total_buckets(cells, omitted),
        "score_rank": ranked,
        "modal_score": ranked[0] if ranked else None,
        "omitted_probability_bound": omitted,
        "grid_limit": limit,
        "low_score_cells": {
            f"{x}-{y}": cells.get((x, y), 0.0) for x in (0, 1) for y in (0, 1)
        },
    }
    if line is not None:
        handicap = handicap_from_cells(cells, line)
        view["handicap"] = handicap
        view["handicap_mass"] = sum(handicap.values()) + omitted
    return view


def _batch_key(row):
    if row.get("completed_at") and row.get("available_at"):
        return max(clock(row["completed_at"]), clock(row["available_at"])).isoformat()
    return row["match_date"]


def _elo(rows: list[dict], configs) -> dict:
    ordered = sorted(rows, key=lambda row: (_batch_key(row), row["season_id"], row["source_match_id"]))
    states = {}
    for k, points, gamma in sorted({(cfg.k, cfg.home_points, cfg.gamma) for _, cfg in configs}):
        if gamma != 1.0:
            raise ValueError("UNSUPPORTED_ELO_SEASON_REGRESSION")
        state = {}
        for _, group in groupby(ordered, key=_batch_key):
            deltas = defaultdict(list)
            for row in group:
                home, away = row["home_team_id"], row["away_team_id"]
                expected = _share(state.get(home, 1500.0), state.get(away, 1500.0), points)
                actual = 1.0 if row["ft_home"] > row["ft_away"] else 0.0 if row["ft_home"] < row["ft_away"] else 0.5
                change = k * (actual - expected)
                deltas[home].append(change)
                deltas[away].append(-change)
            for team, changes in deltas.items():
                state[team] = state.get(team, 1500.0) + fsum(changes)
        states[(k, points, gamma)] = state
    base = 0.28 if len(rows) < 30 else min(0.40, max(
        0.15, sum(row["ft_home"] == row["ft_away"] for row in rows) / len(rows)
    ))
    return states, base


def _elo_probs(home: float, away: float, cfg, base: float) -> dict:
    delta = (home + cfg.home_points - away) / 400.0
    share = _share(home, away, cfg.home_points)
    draw = min(0.40, max(0.05, base * exp(-abs(delta) * cfg.draw_slope)))
    return {"H": (1 - draw) * share, "D": draw, "A": (1 - draw) * (1 - share), "delta": delta}


def forecast_match(fixture: dict, history: list[dict], *, line: float | None = None) -> dict:
    """One match. Missing models stay missing. Experimental Elo does not replace K20."""
    window, coverage = admit_history(fixture, history)
    weights = _weights(window, fixture["match_date"]) if window else []
    kappa = float(DEFAULT_PARAMS["poisson_k"])
    rho = float(DEFAULT_PARAMS["rho"])
    priors = estimate_league_priors(
        [(int(row["ft_home"]), int(row["ft_away"])) for row in window], weights or None
    )
    home_index, home_stats = _team_view(window, weights, fixture["home_team_id"], "home", kappa)
    away_index, away_stats = _team_view(window, weights, fixture["away_team_id"], "away", kappa)
    # Rebuild indexes against the real league mean. The first pass only counted samples.
    home_samples, home_w = [], []
    away_samples, away_w = [], []
    for row, weight in zip(window, weights):
        if row["home_team_id"] == fixture["home_team_id"]:
            home_samples.append(MatchSample(int(row["ft_home"]), int(row["ft_away"]), "home"))
            home_w.append(weight)
        elif row["away_team_id"] == fixture["home_team_id"]:
            home_samples.append(MatchSample(int(row["ft_away"]), int(row["ft_home"]), "away"))
            home_w.append(weight)
        if row["home_team_id"] == fixture["away_team_id"]:
            away_samples.append(MatchSample(int(row["ft_home"]), int(row["ft_away"]), "home"))
            away_w.append(weight)
        elif row["away_team_id"] == fixture["away_team_id"]:
            away_samples.append(MatchSample(int(row["ft_away"]), int(row["ft_home"]), "away"))
            away_w.append(weight)
    home_index = build_weighted_prekick_index(
        fixture["home_team_id"], "home", home_samples, home_w, league_mu=priors.mu, poisson_k=kappa
    )
    away_index = build_weighted_prekick_index(
        fixture["away_team_id"], "away", away_samples, away_w, league_mu=priors.mu, poisson_k=kappa
    )
    home_stats["attack_raw"] = home_index.attack_raw
    home_stats["defense_raw"] = home_index.defense_raw
    home_stats["attack"] = home_index.attack_index
    home_stats["defense"] = home_index.defense_index
    away_stats["attack_raw"] = away_index.attack_raw
    away_stats["defense_raw"] = away_index.defense_raw
    away_stats["attack"] = away_index.attack_index
    away_stats["defense"] = away_index.defense_index

    league_n = len(window)
    poisson = dixon = None
    poisson_reason = dixon_reason = None
    if league_n < int(DEFAULT_PARAMS["min_league_matches"]):
        poisson_reason = dixon_reason = "LEAGUE_FT_INSUFFICIENT"
    elif home_stats["matches"] < int(DEFAULT_PARAMS["min_venue_samples"]) or away_stats["matches"] < int(
        DEFAULT_PARAMS["min_venue_samples"]
    ):
        poisson_reason = dixon_reason = "TEAM_FT_INSUFFICIENT"
    else:
        lambda_home, lambda_away = expected_goals(
            home_index,
            away_index,
            league_home=priors.home_gpg,
            league_away=priors.away_gpg,
            attack_contrast=float(DEFAULT_PARAMS["attack_contrast"]),
        )
        poisson = _matrix_view(lambda_home, lambda_away, 0.0, line)
        dixon = _matrix_view(lambda_home, lambda_away, rho, line)
        factor = 1.0
        if home_index.attack_index > 0 and away_index.attack_index > 0:
            factor = (home_index.attack_index / away_index.attack_index) ** float(DEFAULT_PARAMS["attack_contrast"])
        for view in (poisson, dixon):
            view["attack_contrast_factor"] = factor

    elo_block = {"baseline": None, "experiments": {}, "reason": None}
    if home_stats["matches"] < int(DEFAULT_PARAMS["min_venue_samples"]) or away_stats["matches"] < int(
        DEFAULT_PARAMS["min_venue_samples"]
    ):
        elo_block["reason"] = "ELO_TEAM_INSUFFICIENT"
    else:
        _, configs, _ = load_config()
        states, base = _elo(window, configs)
        for name, cfg in configs:
            state = states[(cfg.k, cfg.home_points, cfg.gamma)]
            home_rating = state.get(fixture["home_team_id"], 1500.0)
            away_rating = state.get(fixture["away_team_id"], 1500.0)
            probs = _elo_probs(home_rating, away_rating, cfg, base)
            record = {
                "k": cfg.k,
                "home_points": cfg.home_points,
                "draw_slope": cfg.draw_slope,
                "gamma": cfg.gamma,
                "home_rating": home_rating,
                "away_rating": away_rating,
                "one_x_two": {key: probs[key] for key in "HDA"},
                "rating_delta": probs["delta"],
                "history_rows": len(window),
            }
            if name == "production_baseline":
                elo_block["baseline"] = record
            else:
                elo_block["experiments"][name] = record

    ht_rows = [row for row in window if row.get("ht_home") not in (None, "") and row.get("ht_away") not in (None, "")]
    htft = {"probabilities": None, "reason": None}
    if poisson is None:
        htft["reason"] = poisson_reason
    elif len(ht_rows) < int(DEFAULT_PARAMS["min_ht_samples"]):
        htft["reason"] = "HISTORICAL_HT_INSUFFICIENT" if ht_rows else "HISTORICAL_HT_MISSING"
    else:
        ht_goals = sum(int(row["ht_home"]) + int(row["ht_away"]) for row in ht_rows)
        ft_goals = sum(int(row["ft_home"]) + int(row["ft_away"]) for row in ht_rows)
        if not ft_goals:
            htft["reason"] = "HISTORICAL_HT_ZERO_TOTAL"
        else:
            alpha = min(0.60, max(0.30, ht_goals / ft_goals))
            result = independent_htft(
                poisson["lambda_home"], poisson["lambda_away"], rho=rho, alpha_ht=alpha
            )
            htft["probabilities"] = result.probs
            htft["alpha_ht"] = alpha

    kappa_sensitivity = {}
    for experimental in KAPPA_GRID:
        home_k = build_weighted_prekick_index(
            fixture["home_team_id"], "home", home_samples, home_w, league_mu=priors.mu, poisson_k=experimental
        )
        away_k = build_weighted_prekick_index(
            fixture["away_team_id"], "away", away_samples, away_w, league_mu=priors.mu, poisson_k=experimental
        )
        kappa_sensitivity[str(experimental)] = {
            "home_attack": home_k.attack_index,
            "away_attack": away_k.attack_index,
            "used_for_lambda": experimental == kappa,
        }

    poisson_hda = None if poisson is None else poisson["one_x_two"]
    dixon_hda = None if dixon is None else dixon["one_x_two"]
    elo_hda = None if elo_block["baseline"] is None else elo_block["baseline"]["one_x_two"]
    return {
        "version": VERSION,
        "promotion": False,
        "fixture": {
            "competition_id": fixture["competition_id"],
            "season_id": fixture["season_id"],
            "source_name": fixture["source_name"],
            "home_team_id": fixture["home_team_id"],
            "away_team_id": fixture["away_team_id"],
            "home_team_name": fixture.get("home_team_name"),
            "away_team_name": fixture.get("away_team_name"),
            "match_date": fixture["match_date"],
            "kickoff_at": fixture.get("kickoff_at"),
        },
        "coverage": coverage,
        "samples": {
            "league_matches": league_n,
            "league_weight_sum": sum(weights),
            "home": home_stats,
            "away": away_stats,
            "league_mu": priors.mu,
            "league_home_gpg": priors.home_gpg,
            "league_away_gpg": priors.away_gpg,
        },
        "parameters": {
            "day_half_life": DAY_DECAY_HALF_LIFE,
            "poisson_k": kappa,
            "attack_contrast": float(DEFAULT_PARAMS["attack_contrast"]),
            "rho": rho,
            "temperature": float(DEFAULT_PARAMS["temperature_1x2"]),
            "experimental": False,
        },
        "kappa_sensitivity": kappa_sensitivity,
        "poisson": poisson if poisson is not None else {"probabilities": None, "reason": poisson_reason},
        "dixon_coles": dixon if dixon is not None else {"probabilities": None, "reason": dixon_reason},
        "elo": elo_block,
        "comparison": comparison_label(poisson_hda, dixon_hda, elo_hda),
        "htft": htft,
    }
