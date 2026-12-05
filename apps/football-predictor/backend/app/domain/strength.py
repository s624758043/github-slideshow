"""Home/away attack & defense indices with Bayesian smoothing — pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence


VenueSide = Literal["home", "away"]


@dataclass(frozen=True)
class MatchSample:
    """One historical result from the perspective needed for index building."""

    team_goals: int
    opp_goals: int
    venue: VenueSide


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
    home_attack: float
    home_defense: float
    away_attack: float
    away_defense: float


def estimate_league_priors(samples: Sequence[tuple[int, int]]) -> LeaguePriors:
    """samples: list of (home_goals, away_goals) across league."""
    if not samples:
        return LeaguePriors(
            mu=1.3,
            home_attack=1.0,
            home_defense=1.0,
            away_attack=1.0,
            away_defense=1.0,
        )
    hg = [h for h, _ in samples]
    ag = [a for _, a in samples]
    mu_h = sum(hg) / len(hg)
    mu_a = sum(ag) / len(ag)
    mu = (mu_h + mu_a) / 2.0
    # Centered priors ≈ 1.0 relative to league mean
    return LeaguePriors(
        mu=mu if mu > 0 else 1.3,
        home_attack=1.0,
        home_defense=1.0,
        away_attack=1.0,
        away_defense=1.0,
    )


def bayesian_smooth(raw: float, n: int, prior: float, kappa: float) -> float:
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


def expected_goals(
    home_idx: VenueIndex,
    away_idx: VenueIndex,
    *,
    league_mu: float,
    form_home_att: float = 1.0,
    form_home_def: float = 1.0,
    form_away_att: float = 1.0,
    form_away_def: float = 1.0,
    gamma_ctx: float = 1.0,
) -> tuple[float, float]:
    """λ_h, λ_a from independent home/away indices."""
    mu = league_mu if league_mu > 0 else 1.3
    lh = (
        mu
        * home_idx.attack_index
        * away_idx.defense_index
        * form_home_att
        * form_away_def
        * gamma_ctx
    )
    la = (
        mu
        * away_idx.attack_index
        * home_idx.defense_index
        * form_away_att
        * form_home_def
        * gamma_ctx
    )
    return max(lh, 1e-6), max(la, 1e-6)
