"""Home/away attack & defense indices with Bayesian smoothing — pure functions."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Sequence


VenueSide = Literal["home", "away"]


@dataclass(frozen=True)
class MatchSample:
    """One historical result from the perspective needed for index building."""

    team_goals: int
    opp_goals: int
    venue: VenueSide
    # Calendar day YYYY-MM-DD. Absent on the match-count path.
    match_date: str | None = None


@dataclass(frozen=True)
class VenueIndex:
    team_key: str
    venue_side: VenueSide
    sample_size: int
    attack_raw: float
    defense_raw: float
    attack_index: float
    defense_index: float
    prior_strength: float
    league_attack_prior: float
    league_defense_prior: float


@dataclass(frozen=True)
class LeaguePriors:
    mu: float  # league average goals per team per match
    home_gpg: float  # league home goals per match
    away_gpg: float  # league away goals per match
    home_attack: float
    home_defense: float
    away_attack: float
    away_defense: float


def _empty_league_priors() -> LeaguePriors:
    return LeaguePriors(
        mu=1.3,
        home_gpg=1.3,
        away_gpg=1.3,
        home_attack=1.0,
        home_defense=1.0,
        away_attack=1.0,
        away_defense=1.0,
    )


def estimate_league_priors(
    samples: Sequence[tuple[int, int]],
    weights: Sequence[float] | None = None,
) -> LeaguePriors:
    """samples: list of (home_goals, away_goals) across league.

    ``weights`` lines up with ``samples``. Omit it for an equal weight on every
    match. A weight sum of 0 uses the same 1.3 / 1.3 fallback as an empty list.
    """
    if not samples:
        return _empty_league_priors()
    if weights is None:
        hg = [h for h, _ in samples]
        ag = [a for _, a in samples]
        mu_h = sum(hg) / len(hg)
        mu_a = sum(ag) / len(ag)
    else:
        if len(weights) != len(samples):
            raise ValueError("weights must line up with samples")
        weight_sum = math.fsum(weights)
        if weight_sum <= 0.0:
            return _empty_league_priors()
        mu_h = math.fsum(w * h for w, (h, _) in zip(weights, samples)) / weight_sum
        mu_a = math.fsum(w * a for w, (_, a) in zip(weights, samples)) / weight_sum
    mu = (mu_h + mu_a) / 2.0
    if mu <= 0:
        mu, mu_h, mu_a = 1.3, 1.3, 1.3
    # Relative attack/defense priors stay 1. Team rates are scaled by home_gpg / away_gpg.
    return LeaguePriors(
        mu=mu,
        home_gpg=mu_h,
        away_gpg=mu_a,
        home_attack=1.0,
        home_defense=1.0,
        away_attack=1.0,
        away_defense=1.0,
    )


def bayesian_smooth(raw: float, n: float, prior: float, kappa: float) -> float:
    if kappa < 0:
        raise ValueError("kappa must be non-negative")
    return (n / (n + kappa)) * raw + (kappa / (n + kappa)) * prior if (n + kappa) else prior


def build_venue_index(
    team_key: str,
    venue: VenueSide,
    samples: Sequence[MatchSample],
    *,
    league_mu: float,
    kappa: float = 5.0,
    apply_smoothing: bool = True,
) -> VenueIndex:
    """Attack = avg goals scored / mu; Defense = avg goals conceded / mu (lower better as index used multiplicatively as opp defense)."""
    venue_samples = [s for s in samples if s.venue == venue]
    n = len(venue_samples)
    prior_att = 1.0
    prior_def = 1.0
    if n == 0:
        return VenueIndex(
            team_key=team_key,
            venue_side=venue,
            sample_size=0,
            attack_raw=prior_att,
            defense_raw=prior_def,
            attack_index=prior_att,
            defense_index=prior_def,
            prior_strength=kappa,
            league_attack_prior=prior_att,
            league_defense_prior=prior_def,
        )
    mu = league_mu if league_mu > 0 else 1.3
    att_raw = (sum(s.team_goals for s in venue_samples) / n) / mu
    def_raw = (sum(s.opp_goals for s in venue_samples) / n) / mu
    if apply_smoothing:
        att = bayesian_smooth(att_raw, n, prior_att, kappa)
        deff = bayesian_smooth(def_raw, n, prior_def, kappa)
    else:
        att, deff = att_raw, def_raw
    return VenueIndex(
        team_key=team_key,
        venue_side=venue,
        sample_size=n,
        attack_raw=att_raw,
        defense_raw=def_raw,
        attack_index=att,
        defense_index=deff,
        prior_strength=kappa,
        league_attack_prior=prior_att,
        league_defense_prior=prior_def,
    )


# Match-count half-life for pre-kickoff attack and defense. The match j ago
# has weight 2**(-j/half_life). Shrinkage uses the weight sum in place of the
# match count. 47.41 is the lowest full-sample log loss on a 0.01-match grid
# that still clears the 19964-match gate. League home and away means stay put.
MATCH_DECAY_HALF_LIFE = 47.41


def build_prekick_index(
    team_key: str,
    side: VenueSide,
    samples: Sequence[MatchSample],
    *,
    league_mu: float,
    poisson_k: float = 10.0,
    apply_smoothing: bool = True,
    match_half_life: float = MATCH_DECAY_HALF_LIFE,
) -> VenueIndex:
    """Attack and defense from every pre-kickoff match, home and away.

    ``samples`` is oldest first. The last row is the most recent match.
    Match j ago has weight 2**(-j/match_half_life). The raw rate is that
    weighted mean divided by the league per-team mean. Shrinkage uses the
    weight sum in place of the match count, with strength poisson_k.
    An infinite half-life gives every match weight 1, which is the unweighted
    rate. ``side`` is which end of the fixture this team plays, not a venue filter.
    ``sample_size`` stays the match count, not the weight sum.
    """
    if poisson_k < 0:
        raise ValueError("poisson_k must be non-negative")
    if match_half_life <= 0.0:
        raise ValueError("match_half_life must be positive")
    n = len(samples)
    prior_att = 1.0
    prior_def = 1.0
    if n == 0:
        return VenueIndex(
            team_key=team_key,
            venue_side=side,
            sample_size=0,
            attack_raw=prior_att,
            defense_raw=prior_def,
            attack_index=prior_att,
            defense_index=prior_def,
            prior_strength=poisson_k,
            league_attack_prior=prior_att,
            league_defense_prior=prior_def,
        )
    mu = league_mu if league_mu > 0 else 1.3
    if math.isinf(match_half_life):
        weights = [1.0] * n
    else:
        delta = math.exp(-math.log(2.0) / match_half_life)
        weights = [delta ** (n - 1 - i) for i in range(n)]
    weight_sum = math.fsum(weights)
    scored = math.fsum(w * s.team_goals for w, s in zip(weights, samples))
    conceded = math.fsum(w * s.opp_goals for w, s in zip(weights, samples))
    att_raw = (scored / weight_sum) / mu
    def_raw = (conceded / weight_sum) / mu
    if apply_smoothing:
        att = bayesian_smooth(att_raw, weight_sum, prior_att, poisson_k)
        deff = bayesian_smooth(def_raw, weight_sum, prior_def, poisson_k)
    else:
        att, deff = att_raw, def_raw
    return VenueIndex(
        team_key=team_key,
        venue_side=side,
        sample_size=n,
        attack_raw=att_raw,
        defense_raw=def_raw,
        attack_index=att,
        defense_index=deff,
        prior_strength=poisson_k,
        league_attack_prior=prior_att,
        league_defense_prior=prior_def,
    )


# Minimum of mean log loss over every eligible historical match.
# 0 leaves the attack × defense product unchanged.
ATTACK_CONTRAST = 0.093


def expected_goals(
    home_idx: VenueIndex,
    away_idx: VenueIndex,
    *,
    league_home: float,
    league_away: float,
    form_home_att: float = 1.0,
    form_home_def: float = 1.0,
    form_away_att: float = 1.0,
    form_away_def: float = 1.0,
    gamma_ctx: float = 1.0,
    attack_contrast: float = ATTACK_CONTRAST,
) -> tuple[float, float]:
    """λ = league home/away goals per match × shrunk pre-kickoff attack × opponent defense.

    Indices are already divided by the league per-team mean, so multiplying by
    league_home / league_away restores the match rates. Home λ is then multiplied
    by (home attack / away attack) ** attack_contrast, and away λ by the inverse.
    """
    home_base = league_home if league_home > 0 else 1e-6
    away_base = league_away if league_away > 0 else 1e-6
    lh = (
        home_base
        * home_idx.attack_index
        * away_idx.defense_index
        * form_home_att
        * form_away_def
        * gamma_ctx
    )
    la = (
        away_base
        * away_idx.attack_index
        * home_idx.defense_index
        * form_away_att
        * form_home_def
        * gamma_ctx
    )
    att_home = home_idx.attack_index
    att_away = away_idx.attack_index
    if attack_contrast != 0.0 and att_home > 0.0 and att_away > 0.0:
        factor = (att_home / att_away) ** attack_contrast
        lh *= factor
        la /= factor
    return max(lh, 1e-6), max(la, 1e-6)


# poisson-dc-0.4.4. Last three season labels, weighted by calendar days.
# The match-count half-life above is not applied on this path.
DAY_DECAY_HALF_LIFE = 270.0
SEASON_WINDOW = 3


def day_decay_weight(days: int, half_life_days: float = DAY_DECAY_HALF_LIFE) -> float:
    """Weight of a match finished ``days`` calendar days earlier: 2**(-days/H)."""
    if days < 1:
        raise ValueError("days must be at least 1")
    if half_life_days <= 0.0:
        raise ValueError("half_life_days must be positive")
    return 2.0 ** (-days / float(half_life_days))


def canonical_season_name(league_code: str, season_name: str) -> str:
    """K League 1's single 2026/27 row stays inside the 2026 season."""
    if league_code == "K League 1" and season_name == "2026/27":
        return "2026"
    return season_name


def open_seasons(
    season_first_dates: Sequence[tuple[str, str]],
    match_date: str,
    n_seasons: int = SEASON_WINDOW,
) -> tuple[str, ...]:
    """Season names that have started by ``match_date``, oldest first, last ``n``.

    ``season_first_dates`` is ``(name, earliest YYYY-MM-DD)``. A name whose
    earliest date is after ``match_date`` has not started. Names are already
    canonical. The returned names are the only ones with non-zero weight.
    """
    if n_seasons < 1:
        raise ValueError("n_seasons must be positive")
    earliest: dict[str, str] = {}
    for name, first in season_first_dates:
        if name not in earliest or first < earliest[name]:
            earliest[name] = first
    started = sorted(
        ((name, first) for name, first in earliest.items() if first <= match_date),
        key=lambda item: (item[1], item[0]),
    )
    names = [name for name, _first in started]
    return tuple(names[-n_seasons:])


def build_weighted_prekick_index(
    team_key: str,
    side: VenueSide,
    samples: Sequence[MatchSample],
    weights: Sequence[float],
    *,
    league_mu: float,
    poisson_k: float = 10.0,
) -> VenueIndex:
    """Attack and defense from caller-supplied weights. No match-count decay.

    A weight sum of 0, including an empty window, leaves both indices at 1.
    ``sample_size`` stays the match count.
    """
    if poisson_k < 0:
        raise ValueError("poisson_k must be non-negative")
    if len(weights) != len(samples):
        raise ValueError("weights must line up with samples")
    n = len(samples)
    prior_att = 1.0
    prior_def = 1.0
    weight_sum = math.fsum(weights) if n else 0.0
    if n == 0 or weight_sum <= 0.0:
        return VenueIndex(
            team_key=team_key,
            venue_side=side,
            sample_size=n,
            attack_raw=prior_att,
            defense_raw=prior_def,
            attack_index=prior_att,
            defense_index=prior_def,
            prior_strength=poisson_k,
            league_attack_prior=prior_att,
            league_defense_prior=prior_def,
        )
    if any(w < 0.0 for w in weights):
        raise ValueError("weights must be non-negative")
    mu = league_mu if league_mu > 0 else 1.3
    scored = math.fsum(w * s.team_goals for w, s in zip(weights, samples))
    conceded = math.fsum(w * s.opp_goals for w, s in zip(weights, samples))
    att_raw = (scored / weight_sum) / mu
    def_raw = (conceded / weight_sum) / mu
    att = bayesian_smooth(att_raw, weight_sum, prior_att, poisson_k)
    deff = bayesian_smooth(def_raw, weight_sum, prior_def, poisson_k)
    return VenueIndex(
        team_key=team_key,
        venue_side=side,
        sample_size=n,
        attack_raw=att_raw,
        defense_raw=def_raw,
        attack_index=att,
        defense_index=deff,
        prior_strength=poisson_k,
        league_attack_prior=prior_att,
        league_defense_prior=prior_def,
    )
