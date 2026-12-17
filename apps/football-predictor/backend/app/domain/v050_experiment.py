"""Experimental formulas beside poisson-dc-0.4.4.

The version string is ``poisson-dc-0.5.0-experimental``. It is not a production
model. ``PredictMatch`` keeps ``poisson-dc-0.4.4`` and does not import this
module. Default arguments reproduce the 0.4.4 formulas: day half-life 270,
shrinkage 10, ``N_eff = sum(w)``, both venues, epsilon 0.093, rho -0.05,
one shared half-time alpha, Elo K 20 / home points 60 / season regression 1.

Elo in ``football-backtest-2025-2026/models/elo_model.py`` already takes ``K``
and home points as ``replay(rows, k_factor, home_advantage)``. That function
has no cross-season gamma, and the prediction service does not call it. The
replay below is only for this experiment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from datetime import date
from typing import Iterable, Literal, Mapping, Optional, Sequence

from app.domain.htft import HTFT_KEYS, independent_htft
from app.domain.markets import one_x_two_from_matrix, temperature_scale_1x2
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.strength import (
    ATTACK_CONTRAST,
    DAY_DECAY_HALF_LIFE,
    SEASON_WINDOW,
    MatchSample,
    VenueIndex,
    build_weighted_prekick_index,
    canonical_season_name,
    day_decay_weight,
    estimate_league_priors,
    expected_goals,
    open_seasons,
)

EXPERIMENT_VERSION = "poisson-dc-0.5.0-experimental"
PRODUCTION_VERSION_UNCHANGED = "poisson-dc-0.4.4"
RHO_PRIOR = -0.05
ELO_K_DEFAULT = 20.0
ELO_HOME_DEFAULT = 60.0
ELO_GAMMA_DEFAULT = 1.0
ELO_BASE = 1500.0
DRAW_SLOPE = 0.8
ALPHA_LO = 0.30
ALPHA_HI = 0.60
MIN_LEAGUE = 30
MIN_TEAM = 3
MIN_HT = 30

NEffKind = Literal["sum", "kish"]

# Backtest elo_model.replay already accepts K and home points. It has no gamma.
# PredictMatch does not call that module. Not wired.
ELO_EXISTING_MODULE_NOTE = (
    "未接：football-backtest-2025-2026/models/elo_model.py 的 "
    "replay(rows, k_factor, home_advantage) 能传入 K 和主场分，没有跨赛季回归 γ。"
    "PredictMatch 不调用该模块。实验回放只在本文件。"
)


@dataclass(frozen=True)
class HistoryRow:
    match_id: str
    match_date: str
    country: str
    league: str
    season: str
    home_team: str
    away_team: str
    ft_home: int
    ft_away: int
    ht_home: Optional[int] = None
    ht_away: Optional[int] = None
    kickoff_time: str = ""


@dataclass(frozen=True)
class ExperimentParams:
    """Defaults are the 0.4.4 numbers. Anything else is experimental."""

    half_life_days: float = DAY_DECAY_HALF_LIFE
    kappa: float = 10.0
    n_eff: NEffKind = "sum"
    split_venue: bool = False
    epsilon: float = ATTACK_CONTRAST
    rho: float = RHO_PRIOR
    estimate_rho: bool = False
    kappa_rho: float = 10.0
    elo_k: float = ELO_K_DEFAULT
    elo_home_points: float = ELO_HOME_DEFAULT
    elo_gamma: float = ELO_GAMMA_DEFAULT
    split_alpha: bool = False
    temperature: float = 1.0


@dataclass(frozen=True)
class RhoFit:
    rho: float
    rho_raw: Optional[float]
    sample_ids: tuple[str, ...]
    lambdas: tuple[tuple[str, float, float], ...]


@dataclass
class ExperimentResult:
    model_version: str
    profile: str
    experimental: tuple[str, ...]
    lambda_home: Optional[float]
    lambda_away: Optional[float]
    poisson_1x2: Optional[dict[str, float]]
    dixon_coles_1x2: Optional[dict[str, float]]
    elo_1x2: Optional[dict[str, float]]
    elo_home_rating: Optional[float]
    elo_away_rating: Optional[float]
    htft: Optional[dict[str, float]]
    htft_ft_marginal: Optional[dict[str, float]]
    alpha_home: Optional[float]
    alpha_away: Optional[float]
    rho: float
    tail: Optional[float]
    rho_sample_ids: tuple[str, ...] = field(default_factory=tuple)
    publishable: bool = False

    def as_dict(self) -> dict:
        return {
            "model_version": self.model_version,
            "profile": self.profile,
            "experimental": list(self.experimental),
            "lambda_home": self.lambda_home,
            "lambda_away": self.lambda_away,
            "poisson_1x2": self.poisson_1x2,
            "dixon_coles_1x2": self.dixon_coles_1x2,
            "elo_1x2": self.elo_1x2,
            "elo_home_rating": self.elo_home_rating,
            "elo_away_rating": self.elo_away_rating,
            "htft": self.htft,
            "htft_ft_marginal": self.htft_ft_marginal,
            "alpha_home": self.alpha_home,
            "alpha_away": self.alpha_away,
            "rho": self.rho,
            "tail": self.tail,
            "publishable": self.publishable,
        }


def experimental_flags(params: ExperimentParams) -> tuple[str, ...]:
    flags: list[str] = []
    if params.half_life_days != DAY_DECAY_HALF_LIFE:
        flags.append("half_life")
    if params.kappa != 10.0:
        flags.append("kappa")
    if params.n_eff != "sum":
        flags.append("n_eff_kish")
    if params.split_venue:
        flags.append("split_venue")
    if params.epsilon != ATTACK_CONTRAST:
        flags.append("epsilon")
    if params.estimate_rho:
        flags.append("rho_estimate")
    elif params.rho != RHO_PRIOR:
        flags.append("rho")
    if params.elo_k != ELO_K_DEFAULT:
        flags.append("elo_k")
    if params.elo_home_points != ELO_HOME_DEFAULT:
        flags.append("elo_home")
    if params.elo_gamma != ELO_GAMMA_DEFAULT:
        flags.append("elo_gamma")
    if params.split_alpha:
        flags.append("split_alpha")
    if params.temperature != 1.0:
        flags.append("temperature")
    return tuple(flags)


def profile_name(params: ExperimentParams) -> str:
    if experimental_flags(params):
        return "experimental"
    return "0.4.4"


def league_key(country: str, league: str) -> tuple[str, str]:
    from app.domain.identity import competition_key

    return competition_key(country, league)


def calendar_gap(earlier: str, later: str) -> Optional[int]:
    """Whole days from earlier to later. None when earlier is not strictly before later."""
    gap = (date.fromisoformat(later) - date.fromisoformat(earlier)).days
    if gap < 1:
        return None
    return gap


def weight_of(match_date: str, cutoff: str, half_life_days: float) -> float:
    gap = calendar_gap(match_date, cutoff)
    if gap is None:
        return 0.0
    return day_decay_weight(gap, half_life_days)


def n_effective(weights: Sequence[float], kind: NEffKind = "sum") -> float:
    if kind == "sum":
        return math.fsum(weights)
    if kind == "kish":
        sw = math.fsum(weights)
        sw2 = math.fsum(w * w for w in weights)
        if sw2 <= 0.0:
            return 0.0
        return (sw * sw) / sw2
    raise ValueError(f"unknown n_eff kind {kind}")


def shrunk_rates(
    goals_w: float,
    conceded_w: float,
    weights: Sequence[float],
    mu: float,
    kappa: float,
    kind: NEffKind,
) -> tuple[float, float]:
    """(G/μ + κ) / (N + κ). N is the weight sum, or Kish when that switch is on."""
    n_eff = n_effective(weights, kind)
    if not weights or n_eff <= 0.0:
        return 1.0, 1.0
    mu_use = mu if mu > 0.0 else 1.3
    att = (goals_w / mu_use + kappa) / (n_eff + kappa)
    deff = (conceded_w / mu_use + kappa) / (n_eff + kappa)
    return att, deff


def rho_search_grid() -> tuple[float, ...]:
    return tuple(i / 100.0 for i in range(-20, 6))


def shrink_rho(rho_raw: float, n_rho: int, kappa_rho: float, prior: float = RHO_PRIOR) -> float:
    if kappa_rho < 0:
        raise ValueError("kappa_rho must be non-negative")
    return (n_rho * rho_raw + kappa_rho * prior) / (n_rho + kappa_rho)


def pick_rho(log_lik: Mapping[float, float]) -> float:
    """Closest to -0.05. Equal distance keeps the smaller rho."""
    if not log_lik:
        raise ValueError("empty likelihood")
    best = max(log_lik.values())
    tied = [rho for rho, score in log_lik.items() if score == best]
    return min(tied, key=lambda rho: (abs(rho - RHO_PRIOR), rho))


def apply_season_regression(rating: float, gamma: float) -> float:
    if gamma == 1.0:
        return rating
    return ELO_BASE + gamma * (rating - ELO_BASE)


def _canon(row: HistoryRow) -> str:
    return canonical_season_name(row.league.strip(), row.season)


def _same_league(rows: Iterable[HistoryRow], key: tuple[str, str]) -> list[HistoryRow]:
    picked = [row for row in rows if league_key(row.country, row.league) == key]
    picked.sort(key=lambda row: (row.match_date, row.match_id))
    return picked


def _window_names(rows: Sequence[HistoryRow], cutoff: str, season: str, league: str) -> tuple[str, ...]:
    starts = [(_canon(row), row.match_date) for row in rows]
    starts.append((canonical_season_name(league, season), cutoff))
    return open_seasons(starts, cutoff, SEASON_WINDOW)


def _earlier(rows: Sequence[HistoryRow], cutoff: str) -> list[HistoryRow]:
    return [row for row in rows if calendar_gap(row.match_date, cutoff) is not None]


@dataclass(frozen=True)
class _SideFit:
    attack: float
    defense: float
    n_all: int
    n_venue: int
    n_eff: float


def _played(row: HistoryRow, team: str) -> Optional[str]:
    if row.home_team == team:
        return "home"
    if row.away_team == team:
        return "away"
    return None


def _accumulate(
    rows: Sequence[HistoryRow],
    team: str,
    *,
    venue_only: Optional[str],
    cutoff: str,
    window: set[str],
    half_life: float,
) -> tuple[list[MatchSample], list[float], int, int]:
    samples: list[MatchSample] = []
    weights: list[float] = []
    n_all = 0
    n_venue = 0
    for row in rows:
        side = _played(row, team)
        if side is None or calendar_gap(row.match_date, cutoff) is None:
            continue
        n_all += 1
        if side == "home" and venue_only in (None, "home"):
            n_venue += 1
        elif side == "away" and venue_only in (None, "away"):
            n_venue += 1
        if venue_only is not None and side != venue_only:
            continue
        if _canon(row) not in window:
            continue
        w = weight_of(row.match_date, cutoff, half_life)
        if w <= 0.0:
            continue
        if side == "home":
            samples.append(MatchSample(row.ft_home, row.ft_away, "home", match_date=row.match_date))
        else:
            samples.append(MatchSample(row.ft_away, row.ft_home, "away", match_date=row.match_date))
        weights.append(w)
    if venue_only is None:
        n_venue = n_all
    return samples, weights, n_all, n_venue


def _index_from_samples(
    samples: Sequence[MatchSample],
    weights: Sequence[float],
    *,
    mu: float,
    kappa: float,
    kind: NEffKind,
    side: str,
) -> tuple[float, float, float]:
    if kind == "sum":
        idx = build_weighted_prekick_index(
            "t",
            side,  # type: ignore[arg-type]
            samples,
            weights,
            league_mu=mu,
            poisson_k=kappa,
        )
        return idx.attack_index, idx.defense_index, math.fsum(weights)
    goals = math.fsum(w * s.team_goals for w, s in zip(weights, samples))
    conceded = math.fsum(w * s.opp_goals for w, s in zip(weights, samples))
    att, deff = shrunk_rates(goals, conceded, weights, mu, kappa, kind)
    return att, deff, n_effective(weights, kind)


def _as_index(attack: float, defense: float, n: int, kappa: float, side: str) -> VenueIndex:
    return VenueIndex(
        team_key="t",
        venue_side=side,  # type: ignore[arg-type]
        sample_size=n,
        attack_raw=attack,
        defense_raw=defense,
        attack_index=attack,
        defense_index=defense,
        prior_strength=kappa,
        league_attack_prior=1.0,
        league_defense_prior=1.0,
    )


@dataclass(frozen=True)
class MatchFit:
    lambda_home: float
    lambda_away: float
    mu: float
    mu_home: float
    mu_away: float
    attack_home: float
    defense_home: float
    attack_away: float
    defense_away: float
    n_league: int
    n_home: int
    n_away: int
    n_home_venue: int
    n_away_venue: int
    publishable: bool
    window: tuple[str, ...]


def match_fit(rows: Sequence[HistoryRow], fixture: HistoryRow, params: ExperimentParams) -> MatchFit:
    """Rates for one fixture. Scores on the fixture date stay out. kickoff_time is ignored."""
    key = league_key(fixture.country, fixture.league)
    league_rows = _same_league(rows, key)
    earlier = [row for row in _earlier(league_rows, fixture.match_date) if row.match_id != fixture.match_id]
    window = _window_names(league_rows, fixture.match_date, fixture.season, fixture.league.strip())
    window_set = set(window)
    weighted = [row for row in earlier if _canon(row) in window_set]
    weights = [weight_of(row.match_date, fixture.match_date, params.half_life_days) for row in weighted]
    priors = estimate_league_priors([(row.ft_home, row.ft_away) for row in weighted], weights or None)
    home_only = "home" if params.split_venue else None
    away_only = "away" if params.split_venue else None
    home_samples, home_w, n_home, n_home_venue = _accumulate(
        earlier,
        fixture.home_team,
        venue_only=home_only,
        cutoff=fixture.match_date,
        window=window_set,
        half_life=params.half_life_days,
    )
    away_samples, away_w, n_away, n_away_venue = _accumulate(
        earlier,
        fixture.away_team,
        venue_only=away_only,
        cutoff=fixture.match_date,
        window=window_set,
        half_life=params.half_life_days,
    )
    ah, dh, _ = _index_from_samples(
        home_samples, home_w, mu=priors.mu, kappa=params.kappa, kind=params.n_eff, side="home"
    )
    aa, da, _ = _index_from_samples(
        away_samples, away_w, mu=priors.mu, kappa=params.kappa, kind=params.n_eff, side="away"
    )
    lh, la = expected_goals(
        _as_index(ah, dh, len(home_samples), params.kappa, "home"),
        _as_index(aa, da, len(away_samples), params.kappa, "away"),
        league_home=priors.home_gpg,
        league_away=priors.away_gpg,
        attack_contrast=params.epsilon,
    )
    n_league = len(earlier)
    if params.split_venue:
        publishable = n_league >= MIN_LEAGUE and n_home_venue >= MIN_TEAM and n_away_venue >= MIN_TEAM
    else:
        publishable = n_league >= MIN_LEAGUE and n_home >= MIN_TEAM and n_away >= MIN_TEAM
    return MatchFit(
        lambda_home=lh,
        lambda_away=la,
        mu=priors.mu,
        mu_home=priors.home_gpg,
        mu_away=priors.away_gpg,
        attack_home=ah,
        defense_home=dh,
        attack_away=aa,
        defense_away=da,
        n_league=n_league,
        n_home=n_home,
        n_away=n_away,
        n_home_venue=n_home_venue,
        n_away_venue=n_away_venue,
        publishable=publishable,
        window=window,
    )


def one_x_two_dict(lh: float, la: float, rho: float) -> tuple[dict[str, float], float]:
    matrix = build_dixon_coles_matrix(lh, la, rho=rho, max_goals=8, compute_max=20)
    ox = one_x_two_from_matrix(matrix)
    probs = temperature_scale_1x2({"H": ox.home, "D": ox.draw, "A": ox.away}, 1.0)
    return probs, float(matrix.tail_prob)


def estimate_rho(
    rows: Sequence[HistoryRow],
    fixture: HistoryRow,
    params: ExperimentParams,
) -> RhoFit:
    """Nested pre-match lambdas. Same-day and later matches stay out of the sum."""
    key = league_key(fixture.country, fixture.league)
    league_rows = _same_league(rows, key)
    earlier = _earlier(league_rows, fixture.match_date)
    base = ExperimentParams(
        half_life_days=params.half_life_days,
        kappa=params.kappa,
        n_eff=params.n_eff,
        split_venue=params.split_venue,
        epsilon=params.epsilon,
        rho=RHO_PRIOR,
        estimate_rho=False,
    )
    sample_ids: list[str] = []
    lambdas: list[tuple[str, float, float]] = []
    scores: list[tuple[int, int]] = []
    for row in earlier:
        fit = match_fit(league_rows, row, base)
        sample_ids.append(row.match_id)
        lambdas.append((row.match_id, fit.lambda_home, fit.lambda_away))
        scores.append((row.ft_home, row.ft_away))
    if not scores:
        return RhoFit(RHO_PRIOR, None, tuple(), tuple())
    grid = rho_search_grid()
    log_lik = {rho: 0.0 for rho in grid}
    for rho in grid:
        total = 0.0
        for (lh, la), (hg, ag) in zip(((item[1], item[2]) for item in lambdas), scores):
            matrix = build_dixon_coles_matrix(lh, la, rho=rho, max_goals=20, compute_max=20)
            if 0 <= hg <= 20 and 0 <= ag <= 20:
                p = float(matrix.full_grid[hg, ag])
            else:
                p = float(matrix.tail_prob)
            total += math.log(max(p, 1e-15))
        log_lik[rho] = total
    raw = pick_rho(log_lik)
    post = shrink_rho(raw, len(scores), params.kappa_rho)
    return RhoFit(post, raw, tuple(sample_ids), tuple(lambdas))


def _clip(value: float, lo: float, hi: float) -> float:
    return min(max(value, lo), hi)


def half_alphas(
    rows: Sequence[HistoryRow],
    fixture: HistoryRow,
    *,
    split: bool,
    league_ht_prior: object = None,
) -> Optional[tuple[float, float]]:
    """One shared alpha, or experimental home/away alphas. The prior argument is ignored."""
    del league_ht_prior
    key = league_key(fixture.country, fixture.league)
    earlier = [
        row
        for row in _earlier(_same_league(rows, key), fixture.match_date)
        if row.match_id != fixture.match_id
        and row.ht_home is not None
        and row.ht_away is not None
        and row.ht_home <= row.ft_home
        and row.ht_away <= row.ft_away
    ]
    if len(earlier) < MIN_HT:
        return None
    sum_ft = sum(row.ft_home + row.ft_away for row in earlier)
    sum_ht = sum((row.ht_home or 0) + (row.ht_away or 0) for row in earlier)
    if sum_ft <= 0:
        return None
    shared = _clip(sum_ht / sum_ft, ALPHA_LO, ALPHA_HI)
    if not split:
        return shared, shared
    sum_ft_h = sum(row.ft_home for row in earlier)
    sum_ft_a = sum(row.ft_away for row in earlier)
    if sum_ft_h <= 0 or sum_ft_a <= 0:
        return None
    sum_ht_h = sum(row.ht_home or 0 for row in earlier)
    sum_ht_a = sum(row.ht_away or 0 for row in earlier)
    return (
        _clip(sum_ht_h / sum_ft_h, ALPHA_LO, ALPHA_HI),
        _clip(sum_ht_a / sum_ft_a, ALPHA_LO, ALPHA_HI),
    )


def htft_two_alpha(
    lambda_home: float,
    lambda_away: float,
    alpha_home: float,
    alpha_away: float,
    *,
    rho: float = RHO_PRIOR,
) -> dict[str, float]:
    """State-dependent half model with separate alphas. Equal alphas match ``independent_htft``."""
    if alpha_home == alpha_away:
        model = independent_htft(lambda_home, lambda_away, rho=rho, alpha_ht=alpha_home)
        return dict(model.probs)
    from app.domain.htft import _result_letter

    mult = {"H": (0.90, 1.10), "D": (1.00, 1.00), "A": (1.10, 0.90)}
    max_goals = 6
    lh_ht = max(lambda_home * alpha_home, 1e-6)
    la_ht = max(lambda_away * alpha_away, 1e-6)
    ht_mat = build_dixon_coles_matrix(lh_ht, la_ht, rho=rho, max_goals=max_goals, compute_max=max_goals)
    probs = {key: 0.0 for key in HTFT_KEYS}
    for hx in range(max_goals + 1):
        for hy in range(max_goals + 1):
            p_ht = float(ht_mat.grid[hx, hy])
            if p_ht <= 0.0:
                continue
            state = _result_letter(hx, hy)
            m_h, m_a = mult[state]
            lh_2 = max(lambda_home * (1.0 - alpha_home) * m_h, 1e-6)
            la_2 = max(lambda_away * (1.0 - alpha_away) * m_a, 1e-6)
            second = build_dixon_coles_matrix(lh_2, la_2, rho=rho, max_goals=max_goals, compute_max=max_goals)
            for ux in range(max_goals + 1):
                for uy in range(max_goals + 1):
                    fx, fy = hx + ux, hy + uy
                    probs[state + _result_letter(fx, fy)] += p_ht * float(second.grid[ux, uy])
    total = sum(probs.values())
    return {key: value / total for key, value in probs.items()}


def ft_marginal(probs: Mapping[str, float]) -> dict[str, float]:
    return {
        "H": sum(value for key, value in probs.items() if key[1] == "H"),
        "D": sum(value for key, value in probs.items() if key[1] == "D"),
        "A": sum(value for key, value in probs.items() if key[1] == "A"),
    }


def poisson_convolution_1x2(
    lambda_home: float,
    lambda_away: float,
    alpha_home: float,
    alpha_away: float,
    *,
    support: int = 48,
) -> dict[str, float]:
    """Independent Poisson half plus second half, multipliers 1, no Dixon-Coles."""

    def pmf(lam: float, n: int) -> list[float]:
        out = [0.0] * (n + 1)
        out[0] = math.exp(-lam) if lam > 0.0 else 1.0
        for k in range(1, n + 1):
            out[k] = out[k - 1] * lam / k
        return out

    def conv(left: Sequence[float], right: Sequence[float]) -> list[float]:
        out = [0.0] * (len(left) + len(right) - 1)
        for i, p_left in enumerate(left):
            for j, p_right in enumerate(right):
                out[i + j] += p_left * p_right
        return out

    home = conv(pmf(alpha_home * lambda_home, support), pmf((1.0 - alpha_home) * lambda_home, support))
    away = conv(pmf(alpha_away * lambda_away, support), pmf((1.0 - alpha_away) * lambda_away, support))
    h = d = a = 0.0
    for x, px in enumerate(home):
        for y, py in enumerate(away):
            p = px * py
            if x > y:
                h += p
            elif x == y:
                d += p
            else:
                a += p
    total = h + d + a
    return {"H": h / total, "D": d / total, "A": a / total}


def direct_poisson_1x2(lambda_home: float, lambda_away: float, *, support: int = 96) -> dict[str, float]:
    def pmf(lam: float, n: int) -> list[float]:
        out = [0.0] * (n + 1)
        out[0] = math.exp(-lam) if lam > 0.0 else 1.0
        for k in range(1, n + 1):
            out[k] = out[k - 1] * lam / k
        return out

    home = pmf(lambda_home, support)
    away = pmf(lambda_away, support)
    h = d = a = 0.0
    for x, px in enumerate(home):
        for y, py in enumerate(away):
            p = px * py
            if x > y:
                h += p
            elif x == y:
                d += p
            else:
                a += p
    total = h + d + a
    return {"H": h / total, "D": d / total, "A": a / total}


def draw_base(rows: Sequence[HistoryRow], cutoff: str) -> float:
    used = [row for row in rows if row.match_date < cutoff]
    if len(used) < MIN_LEAGUE:
        return 0.28
    rate = sum(1 for row in used if row.ft_home == row.ft_away) / len(used)
    return _clip(rate, 0.15, 0.40)


def elo_triplet(
    rating_home: float,
    rating_away: float,
    home_points: float,
    base: float,
) -> dict[str, float]:
    delta = (rating_home + home_points - rating_away) / 400.0
    share = 1.0 / (1.0 + 10 ** (-delta))
    draw = base * math.exp(-abs(delta) * DRAW_SLOPE)
    draw = _clip(draw, 0.05, 0.40)
    return {"H": (1.0 - draw) * share, "D": draw, "A": (1.0 - draw) * (1.0 - share)}


@dataclass(frozen=True)
class EloPrematch:
    match_id: str
    home_rating: Optional[float]
    away_rating: Optional[float]


def replay_elo(
    rows: Sequence[HistoryRow],
    *,
    k_factor: float = ELO_K_DEFAULT,
    home_points: float = ELO_HOME_DEFAULT,
    gamma: float = ELO_GAMMA_DEFAULT,
) -> list[EloPrematch]:
    """Prematch ratings. Same-day matches are read before any of them updates."""
    ordered = sorted(rows, key=lambda row: (row.match_date, row.match_id))
    season_first: dict[str, str] = {}
    for row in ordered:
        name = _canon(row)
        current = season_first.get(name)
        if current is None or row.match_date < current:
            season_first[name] = row.match_date
    rating: dict[str, float] = {}
    seen: set[str] = set()
    stored: list[EloPrematch] = []
    index = 0
    while index < len(ordered):
        day = ordered[index].match_date
        group: list[HistoryRow] = []
        while index < len(ordered) and ordered[index].match_date == day:
            group.append(ordered[index])
            index += 1
        if any(season_first.get(_canon(row)) == day for row in group):
            for team in list(seen):
                rating[team] = apply_season_regression(rating[team], gamma)
        for row in group:
            stored.append(
                EloPrematch(
                    row.match_id,
                    rating[row.home_team] if row.home_team in seen else None,
                    rating[row.away_team] if row.away_team in seen else None,
                )
            )
        for row in group:
            _elo_update(rating, seen, row, k_factor, home_points)
    return stored


def _expected_home(rating_home: float, rating_away: float, home_points: float) -> float:
    return 1.0 / (1.0 + 10 ** (-((rating_home + home_points) - rating_away) / 400.0))


def _elo_update(
    rating: dict[str, float],
    seen: set[str],
    row: HistoryRow,
    k_factor: float,
    home_points: float,
) -> None:
    rating.setdefault(row.home_team, ELO_BASE)
    rating.setdefault(row.away_team, ELO_BASE)
    expected = _expected_home(rating[row.home_team], rating[row.away_team], home_points)
    if row.ft_home > row.ft_away:
        score = 1.0
    elif row.ft_home == row.ft_away:
        score = 0.5
    else:
        score = 0.0
    rating[row.home_team] = rating[row.home_team] + k_factor * (score - expected)
    rating[row.away_team] = rating[row.away_team] + k_factor * ((1.0 - score) - (1.0 - expected))
    seen.add(row.home_team)
    seen.add(row.away_team)


def elo_for_fixture(
    rows: Sequence[HistoryRow],
    fixture: HistoryRow,
    params: ExperimentParams,
) -> tuple[Optional[float], Optional[float], Optional[dict[str, float]]]:
    key = league_key(fixture.country, fixture.league)
    league_rows = _same_league(rows, key)
    earlier = _earlier(league_rows, fixture.match_date)
    shell = HistoryRow(
        match_id=fixture.match_id,
        match_date=fixture.match_date,
        country=fixture.country,
        league=fixture.league,
        season=fixture.season,
        home_team=fixture.home_team,
        away_team=fixture.away_team,
        ft_home=0,
        ft_away=0,
        kickoff_time=fixture.kickoff_time,
    )
    stored = replay_elo(
        [*earlier, shell],
        k_factor=params.elo_k,
        home_points=params.elo_home_points,
        gamma=params.elo_gamma,
    )
    pre = next(item for item in stored if item.match_id == fixture.match_id)
    if pre.home_rating is None or pre.away_rating is None:
        return pre.home_rating, pre.away_rating, None
    base_rows = [row for row in earlier]
    base = draw_base(base_rows, fixture.match_date)
    probs = elo_triplet(pre.home_rating, pre.away_rating, params.elo_home_points, base)
    return pre.home_rating, pre.away_rating, probs


def pack_probabilities(
    lambda_home: Optional[float],
    lambda_away: Optional[float],
    elo: Optional[dict[str, float]],
    rho: float,
) -> dict[str, Optional[dict[str, float]]]:
    """Three separate distributions. A missing Elo is left empty."""
    if lambda_home is None or lambda_away is None:
        return {"poisson_1x2": None, "dixon_coles_1x2": None, "elo_1x2": elo}
    poisson, _tail = one_x_two_dict(lambda_home, lambda_away, 0.0)
    dc, _tail_dc = one_x_two_dict(lambda_home, lambda_away, rho)
    return {"poisson_1x2": poisson, "dixon_coles_1x2": dc, "elo_1x2": elo}


def predict_experiment(
    rows: Sequence[HistoryRow],
    fixture: HistoryRow,
    params: Optional[ExperimentParams] = None,
    *,
    league_ht_prior: object = None,
) -> ExperimentResult:
    params = params or ExperimentParams()
    flags = experimental_flags(params)
    fit = match_fit(rows, fixture, params)
    rho_ids: tuple[str, ...] = tuple()
    rho = params.rho
    if params.estimate_rho:
        fitted = estimate_rho(rows, fixture, params)
        rho = fitted.rho
        rho_ids = fitted.sample_ids
    publish = fit.publishable
    lh = fit.lambda_home if publish else None
    la = fit.lambda_away if publish else None
    elo_h, elo_a, elo_probs = elo_for_fixture(rows, fixture, params)
    packed = pack_probabilities(lh, la, elo_probs, rho)
    alphas = half_alphas(rows, fixture, split=params.split_alpha, league_ht_prior=league_ht_prior)
    htft_probs = None
    marginal = None
    alpha_h = alpha_a = None
    tail = None
    if publish and lh is not None and la is not None:
        _pois, tail = one_x_two_dict(lh, la, rho)
        if alphas is not None:
            alpha_h, alpha_a = alphas
            if params.split_alpha:
                htft_probs = htft_two_alpha(lh, la, alpha_h, alpha_a, rho=rho)
            else:
                htft_probs = dict(independent_htft(lh, la, rho=rho, alpha_ht=alpha_h).probs)
            marginal = ft_marginal(htft_probs)
    return ExperimentResult(
        model_version=EXPERIMENT_VERSION,
        profile=profile_name(params),
        experimental=flags,
        lambda_home=lh,
        lambda_away=la,
        poisson_1x2=packed["poisson_1x2"],
        dixon_coles_1x2=packed["dixon_coles_1x2"],
        elo_1x2=packed["elo_1x2"],
        elo_home_rating=elo_h,
        elo_away_rating=elo_a,
        htft=htft_probs,
        htft_ft_marginal=marginal,
        alpha_home=alpha_h,
        alpha_away=alpha_a,
        rho=rho,
        tail=tail,
        rho_sample_ids=rho_ids,
        publishable=publish,
    )


_LOGFACT6 = np.array([math.lgamma(k + 1) for k in range(7)], dtype=np.float64)


def nine_cell_grid(
    lambda_home,
    lambda_away,
    alpha_home,
    alpha_away,
    *,
    rho: float = -0.05,
    state_dependent: bool = True,
    max_goals: int = 6,
) -> np.ndarray:
    """Nine HT/FT cells on a renormalized 0..max_goals score grid.

    ``state_dependent`` uses the home-lead / level / away-lead second-half
    multipliers and Dixon-Coles tau. The convolution arm turns both off, so
    the two halves are independent Poisson splits of the same full-time λ.
    Rows are matches. The nine columns follow ``HTFT_KEYS``.
    """
    if max_goals != 6:
        raise ValueError("this grid is fixed at 0..6")
    lh = np.asarray(lambda_home, dtype=np.float64).reshape(-1)
    la = np.asarray(lambda_away, dtype=np.float64).reshape(-1)
    ah = np.asarray(alpha_home, dtype=np.float64).reshape(-1)
    aa = np.asarray(alpha_away, dtype=np.float64).reshape(-1)
    n = lh.shape[0]
    goals = np.arange(7, dtype=np.float64)

    def joint(lam_h, lam_a, rho_value: float) -> np.ndarray:
        lam_h = np.maximum(lam_h, 1e-6)
        lam_a = np.maximum(lam_a, 1e-6)
        log_h = -lam_h[:, None] + goals * np.log(lam_h)[:, None] - _LOGFACT6
        log_a = -lam_a[:, None] + goals * np.log(lam_a)[:, None] - _LOGFACT6
        grid = np.exp(log_h)[:, :, None] * np.exp(log_a)[:, None, :]
        if rho_value != 0.0:
            grid[:, 0, 0] *= np.maximum(0.0, 1.0 - lam_h * lam_a * rho_value)
            grid[:, 0, 1] *= np.maximum(0.0, 1.0 + lam_h * rho_value)
            grid[:, 1, 0] *= np.maximum(0.0, 1.0 + lam_a * rho_value)
            grid[:, 1, 1] *= np.maximum(0.0, 1.0 - rho_value)
        total = grid.sum(axis=(1, 2), keepdims=True)
        return grid / total

    ht = joint(lh * ah, la * aa, rho if state_dependent else 0.0)
    mult = ((0.90, 1.10), (1.0, 1.0), (1.10, 0.90)) if state_dependent else ((1.0, 1.0),) * 3
    second_rho = rho if state_dependent else 0.0
    seconds = [
        joint(lh * (1.0 - ah) * pair[0], la * (1.0 - aa) * pair[1], second_rho) for pair in mult
    ]
    letters = np.ones((7, 7), dtype=np.int8)
    xs = np.arange(7)[:, None]
    ys = np.arange(7)[None, :]
    letters[xs > ys] = 0
    letters[xs < ys] = 2
    acc = np.zeros((n, 9), dtype=np.float64)
    for hx in range(7):
        for hy in range(7):
            state = int(letters[hx, hy])
            piece = ht[:, hx, hy]
            block = seconds[state]
            for ux in range(7):
                for uy in range(7):
                    fx = hx + ux
                    fy = hy + uy
                    ft = 0 if fx > fy else 2 if fx < fy else 1
                    acc[:, state * 3 + ft] += piece * block[:, ux, uy]
    acc /= acc.sum(axis=1, keepdims=True)
    return acc


def fit_rho(lambda_home, lambda_away, home_goals, away_goals, *, prior: float = -0.05, kappa: float = 10.0) -> tuple[float, dict]:
    """Shrink a rho chosen on these rows only.

    The search is a fixed golden section on the mean analytical score log
    probability, inside the rho values that keep at least 30 matches in the
    positive-tau region. It does not read any row that the caller left out.
    """
    from app.domain.poisson import dixon_coles_log_prob
    from app.domain.v050_config import shrink_rho

    lh = np.asarray(lambda_home, dtype=np.float64).reshape(-1)
    la = np.asarray(lambda_away, dtype=np.float64).reshape(-1)
    yh = np.asarray(home_goals).reshape(-1)
    ya = np.asarray(away_goals).reshape(-1)
    if len(lh) < 30:
        return float(prior), {"status": "fallback", "n": int(len(lh)), "raw": float(prior), "lo": None}
    # One queue: every candidate rho is scored on all training rows.
    # The interval is the rhos that keep tau positive on every one of those rows.
    bound = np.maximum(-1.0 / np.maximum(lh, 1e-6), -1.0 / np.maximum(la, 1e-6))
    lo = float(bound.max()) + 1e-6
    hi = 0.0
    if lo >= hi:
        return float(prior), {"status": "fallback", "n": int(len(lh)), "raw": float(prior), "lo": lo}

    def mean_nll(rho: float) -> float:
        log_p = dixon_coles_log_prob(lh, la, yh, ya, rho)
        if not np.isfinite(log_p).all():
            return 1e9
        return float((-log_p).mean())

    prior_used = float(prior)
    if not (lo < prior_used < hi):
        prior_used = min(hi - 1e-6, max(lo + 1e-6, prior_used))
    gr = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = lo, hi
    c = b - gr * (b - a)
    d = a + gr * (b - a)
    fc, fd = mean_nll(c), mean_nll(d)
    for _ in range(48):
        if abs(fc - fd) <= 1e-12:
            if abs(c - prior_used) <= abs(d - prior_used):
                b, d, fd = d, c, fc
                c = b - gr * (b - a)
                fc = mean_nll(c)
            else:
                a, c, fc = c, d, fd
                d = a + gr * (b - a)
                fd = mean_nll(d)
        elif fc < fd:
            b, d, fd = d, c, fc
            c = b - gr * (b - a)
            fc = mean_nll(c)
        else:
            a, c, fc = c, d, fd
            d = a + gr * (b - a)
            fd = mean_nll(d)
    raw = c if fc < fd else d
    nll_raw = mean_nll(raw)
    nll_prior = mean_nll(prior_used)
    flat = nll_prior - nll_raw <= 1e-9
    if flat:
        raw = prior_used
    posted = shrink_rho(float(raw), int(len(lh)), kappa=kappa, prior=prior_used)
    return float(posted), {
        "status": "flat_prior" if flat else "fit",
        "n": int(len(lh)),
        "raw": float(raw),
        "lo": lo,
        "mean_nll": nll_prior if flat else nll_raw,
    }


def project_rho(rho: float, lambda_home: float, lambda_away: float) -> float:
    """Move an infeasible rho onto 0, or into this match's open feasible interval.

    Fixed −0.05 can be illegal for a large λ. Zero keeps every tau at 1.
    """
    lh = max(float(lambda_home), 1e-6)
    la = max(float(lambda_away), 1e-6)
    lo = max(-1.0 / lh, -1.0 / la)
    hi = min(1.0, 1.0 / (lh * la))
    if lo < rho < hi and (1.0 - lh * la * rho) > 0.0 and (1.0 - rho) > 0.0:
        return float(rho)
    if lo < 0.0 < hi:
        return 0.0
    return float(lo + 0.5 * (hi - lo))


def l2_lambda(att_h, att_a, def_h, def_a, mu_h, mu_a, beta_h, beta_a, epsilon: float = 0.093):
    """One match after a frozen opponent-strength slope. Labels are not an input."""
    ah = max(att_h * (1.0 + beta_h * (def_a - 1.0)), 1e-3)
    aa = max(att_a * (1.0 + beta_a * (def_h - 1.0)), 1e-3)
    if epsilon == 0.0 or aa <= 0.0:
        factor = 1.0
    else:
        factor = (ah / aa) ** epsilon
    return max(mu_h * ah * def_a * factor, 1e-6), max(mu_a * aa * def_h / factor, 1e-6)
