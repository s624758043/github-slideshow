"""Pure probability interface beside PredictMatch.

``predict(match, historical_data)`` with ``experiment=None`` follows the
poisson-dc-0.4.4 math in ``strength`` / ``poisson`` / ``markets`` / ``htft``.
It does not take odds, stakes, bet selections, or the fixture's own result.

``evaluate`` is a separate function. It is the only place an actual score
is accepted.

Strict completed-time filtering is an experiment. It does not change the
default path. PredictMatch is not imported and is left as it is.

Elo is an independent replay on the same filtered rows. PredictMatch does
not emit it. A missing team stays empty.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional, Sequence

from app.domain.htft import independent_htft
from app.domain.markets import (
    handicap_three_way_probs,
    one_x_two_from_matrix,
    total_goals_probs,
)
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.settlement import settle_handicap_three_way
from app.domain.strength import (
    ATTACK_CONTRAST,
    DAY_DECAY_HALF_LIFE,
    SEASON_WINDOW,
    MatchSample,
    build_weighted_prekick_index,
    canonical_season_name,
    day_decay_weight,
    estimate_league_priors,
    expected_goals,
    open_seasons,
)

PRODUCTION_VERSION = "poisson-dc-0.4.4"
MIN_LEAGUE = 30
MIN_TEAM = 3
MIN_HT = 30
ALPHA_LO = 0.30
ALPHA_HI = 0.60
RHO_DEFAULT = -0.05

# Production version strings an experiment must not reuse.
_PRODUCTION_IDS = frozenset({"poisson-dc-0.4.4", "poisson-dc-0.4.3", "poisson-dc-0.4.2"})


@dataclass(frozen=True)
class MatchSpec:
    """Fixture to price. No odds, stake, selection, or result fields."""

    match_id: str
    match_date: str
    league_id: str
    league: str
    season: str
    home_team: str
    away_team: str
    country: str = ""
    kickoff_at: Optional[str] = None
    handicap_line: float = 0.0
    as_of: Optional[str] = None


@dataclass(frozen=True)
class HistoricalMatch:
    """A finished match that may be used as history. Not the fixture result."""

    match_id: str
    match_date: str
    league_id: str
    league: str
    season: str
    home_team: str
    away_team: str
    ft_home: int
    ft_away: int
    country: str = ""
    kickoff_at: Optional[str] = None
    completed_at: Optional[str] = None
    ht_home: Optional[int] = None
    ht_away: Optional[int] = None
    result_available_at: Optional[str] = None


@dataclass(frozen=True)
class Experiment:
    """Optional path. ``experiment_id`` must not be a production version."""

    experiment_id: str
    strict_completed: bool = False
    half_life_days: float = DAY_DECAY_HALF_LIFE
    kappa: float = 10.0
    epsilon: float = ATTACK_CONTRAST
    rho: float = RHO_DEFAULT
    split_venue: bool = False
    split_alpha: bool = False
    elo_gamma: float = 1.0
    elo_k: float = 20.0
    elo_home: float = 60.0
    elo_draw_slope: float = 0.8


@dataclass(frozen=True)
class ActualResult:
    """Only ``evaluate`` accepts this."""

    ft_home: int
    ft_away: int


@dataclass
class ProbabilityBundle:
    model_version: str
    path: str
    experiment_id: Optional[str]
    parameter_snapshot: dict
    flags: list[str]
    probability_status: str
    lambda_home: Optional[float] = None
    lambda_away: Optional[float] = None
    dixon_coles_1x2: Optional[dict[str, float]] = None
    poisson_1x2: Optional[dict[str, float]] = None
    elo_1x2: Optional[dict[str, float]] = None
    dixon_coles_matrix: Optional[list[list[float]]] = None
    poisson_matrix: Optional[list[list[float]]] = None
    dixon_coles_totals: Optional[dict[str, float]] = None
    poisson_totals: Optional[dict[str, float]] = None
    handicap_service: Optional[dict[str, float]] = None
    handicap_full_grid: Optional[dict[str, float]] = None
    tail: Optional[float] = None
    poisson_tail: Optional[float] = None
    elo_home_rating: Optional[float] = None
    elo_away_rating: Optional[float] = None
    htft: Optional[dict[str, float]] = None
    alpha: Optional[float] = None
    alpha_home: Optional[float] = None
    alpha_away: Optional[float] = None
    sources: dict[str, str] = field(default_factory=dict)
    compatibility: list[str] = field(default_factory=list)
    history_used: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _flags(experiment: Optional[Experiment]) -> list[str]:
    if experiment is None:
        return []
    flags = ["experiment"]
    if experiment.strict_completed:
        flags.append("strict_completed")
    if experiment.half_life_days != DAY_DECAY_HALF_LIFE:
        flags.append("half_life")
    if experiment.kappa != 10.0:
        flags.append("kappa")
    if experiment.epsilon != ATTACK_CONTRAST:
        flags.append("epsilon")
    if experiment.rho != RHO_DEFAULT:
        flags.append("rho")
    if experiment.split_venue:
        flags.append("split_venue")
    if experiment.split_alpha:
        flags.append("split_alpha")
    return flags


def _snapshot(experiment: Optional[Experiment]) -> dict:
    if experiment is None:
        return {
            "model_version": PRODUCTION_VERSION,
            "half_life_days": DAY_DECAY_HALF_LIFE,
            "season_window": SEASON_WINDOW,
            "kappa": 10.0,
            "epsilon": ATTACK_CONTRAST,
            "rho": RHO_DEFAULT,
            "temperature": 1.0,
            "split_venue": False,
            "split_alpha": False,
            "strict_completed": False,
            "league_filter": "league_id",
            "replay_mode": "match_date",
            "completed_at_from_kickoff": False,
        }
    return {
        "model_version": experiment.experiment_id,
        "half_life_days": experiment.half_life_days,
        "season_window": SEASON_WINDOW,
        "kappa": experiment.kappa,
        "epsilon": experiment.epsilon,
        "rho": experiment.rho,
        "temperature": 1.0,
        "split_venue": experiment.split_venue,
        "split_alpha": experiment.split_alpha,
        "strict_completed": experiment.strict_completed,
        "league_filter": "league_id",
        "replay_mode": "strict_completed" if experiment.strict_completed else "match_date",
        "completed_at_from_kickoff": False,
    }


def _parse_stamp(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# Exact offsets that would mean "completion" was invented from the kickoff clock.
_KICKOFF_PROXY_LAGS = (timedelta(0), timedelta(minutes=90), timedelta(minutes=120))


def _is_kickoff_proxy(completed_at: datetime, row_kickoff: Optional[str]) -> bool:
    """True when completed_at is the row kickoff, or kickoff plus 90 or 120 minutes."""
    if not row_kickoff:
        return False
    kick = _parse_stamp(row_kickoff)
    if kick is None or kick.tzinfo is None or completed_at.tzinfo is None:
        return False
    return completed_at - kick in _KICKOFF_PROXY_LAGS


def _proven_before(
    completed_at: Optional[str],
    fixture_kickoff: Optional[str],
    row_kickoff: Optional[str],
) -> bool:
    """A row is finished before this kickoff only with two timezone-aware stamps.

    ``row_kickoff`` is never treated as a completion time. Naive stamps are
    excluded: the day boundary is not reliable without a zone.
    """
    if not completed_at or not fixture_kickoff:
        return False
    done = _parse_stamp(completed_at)
    kick = _parse_stamp(fixture_kickoff)
    if done is None or kick is None:
        return False
    if done.tzinfo is None or kick.tzinfo is None:
        return False
    if done >= kick:
        return False
    if _is_kickoff_proxy(done, row_kickoff):
        return False
    return True


def _gap_days(earlier: str, later: str) -> Optional[int]:
    try:
        gap = (date.fromisoformat(later) - date.fromisoformat(earlier)).days
    except ValueError:
        return None
    if gap < 1:
        return None
    return gap


@dataclass(frozen=True)
class _Used:
    row: HistoricalMatch
    weight_override: Optional[float]
    reason: str


def _clock_verdict(stamp: Optional[str], cutoff: Optional[str], row_kickoff: Optional[str]) -> str:
    """``absent`` when the field is empty. Otherwise ``proven`` or ``rejected``.

    A present stamp that is late, equal to the cutoff, unparsable, naive, or
    a kickoff proxy is rejected. It is not turned back into a date admission.
    """
    if stamp is None or stamp == "":
        return "absent"
    if _proven_before(stamp, cutoff, row_kickoff):
        return "proven"
    return "rejected"


def _aware(stamp: Optional[str]) -> Optional[datetime]:
    if not stamp:
        return None
    parsed = _parse_stamp(stamp)
    if parsed is None or parsed.tzinfo is None:
        return None
    return parsed


def _prediction_cutoff(match: MatchSpec) -> Optional[datetime]:
    """Kickoff, or an earlier as-of. An as-of after kickoff is rejected."""
    kick = _aware(match.kickoff_at)
    if match.as_of:
        as_of = _aware(match.as_of)
        if as_of is None:
            raise ValueError("as_of must be timezone-aware")
        if kick is not None and as_of > kick:
            raise ValueError("as_of cutoff is after kickoff")
        return as_of
    return kick


def _completion_ok(row: HistoricalMatch, cutoff: Optional[datetime]) -> Optional[str]:
    """Trustworthy completion, or None. Publication time is not a completion."""
    done = _aware(row.completed_at)
    if row.completed_at and done is None:
        return None
    if done is None:
        return None
    if cutoff is None or done >= cutoff:
        return None
    if row.kickoff_at:
        row_kick = _aware(row.kickoff_at)
        if row_kick is None or done < row_kick:
            return None
    if _is_kickoff_proxy(done, row.kickoff_at):
        return None
    if row.result_available_at:
        seen = _aware(row.result_available_at)
        if seen is None or seen < done or seen >= cutoff:
            return None
        return "completed_and_visible"
    return "completed_publication_delay_unverified"


def _select(match: MatchSpec, rows: Sequence[HistoricalMatch], strict: bool) -> list[_Used]:
    chosen: list[_Used] = []
    cutoff = _prediction_cutoff(match) if strict else None
    for row in rows:
        if row.league_id != match.league_id or row.match_id == match.match_id:
            continue
        if not strict:
            if _gap_days(row.match_date, match.match_date) is not None:
                chosen.append(_Used(row, None, "earlier_match_date"))
            continue
        verdict = _completion_ok(row, cutoff)
        if verdict is not None:
            if row.match_date and match.match_date and row.match_date > match.match_date:
                continue
            if row.match_date == match.match_date:
                chosen.append(_Used(row, 1.0, "same_day_completed_before_kickoff"))
            elif _gap_days(row.match_date, match.match_date) is not None:
                chosen.append(_Used(row, None, verdict))
            elif not row.match_date:
                chosen.append(_Used(row, 1.0, verdict))
            continue
        if row.completed_at:
            continue
        if _gap_days(row.match_date, match.match_date) is not None:
            chosen.append(_Used(row, None, "date_fallback_no_completion"))
    chosen.sort(key=lambda item: (item.row.match_date or "", item.row.match_id))
    return chosen


def _weight(item: _Used, cutoff: str, half_life: float) -> float:
    if item.weight_override is not None:
        return item.weight_override
    gap = _gap_days(item.row.match_date, cutoff)
    if gap is None:
        return 0.0
    return day_decay_weight(gap, half_life)


def _clip(value: float, lo: float, hi: float) -> float:
    return min(max(value, lo), hi)


def _alphas(used: Sequence[_Used], split: bool) -> Optional[tuple[float, float]]:
    rows = [
        item.row
        for item in used
        if item.row.ht_home is not None
        and item.row.ht_away is not None
        and item.row.ht_home <= item.row.ft_home
        and item.row.ht_away <= item.row.ft_away
    ]
    if len(rows) < MIN_HT:
        return None
    sum_ft = sum(row.ft_home + row.ft_away for row in rows)
    if sum_ft <= 0:
        return None
    shared = _clip(
        sum((row.ht_home or 0) + (row.ht_away or 0) for row in rows) / sum_ft,
        ALPHA_LO,
        ALPHA_HI,
    )
    if not split:
        return shared, shared
    sum_h = sum(row.ft_home for row in rows)
    sum_a = sum(row.ft_away for row in rows)
    if sum_h <= 0 or sum_a <= 0:
        return None
    return (
        _clip(sum(row.ht_home or 0 for row in rows) / sum_h, ALPHA_LO, ALPHA_HI),
        _clip(sum(row.ht_away or 0 for row in rows) / sum_a, ALPHA_LO, ALPHA_HI),
    )


def _full_handicap(matrix, line: float) -> dict[str, float]:
    probs = {"H": 0.0, "D": 0.0, "A": 0.0}
    grid = matrix.full_grid
    n = grid.shape[0]
    for x in range(n):
        for y in range(n):
            outcome = settle_handicap_three_way(x, y, line)
            probs[outcome.value] += float(grid[x, y])
    return probs


def _matrix_payload(matrix) -> tuple[list[list[float]], dict[str, float], dict[str, float], float]:
    ox = one_x_two_from_matrix(matrix)
    totals = {key: float(value) for key, value in total_goals_probs(matrix).items()}
    return (
        [[float(value) for value in row] for row in matrix.full_grid.tolist()],
        {"H": float(ox.home), "D": float(ox.draw), "A": float(ox.away)},
        totals,
        float(matrix.tail_prob),
    )


def _team_count(used: Sequence[_Used], team: str, venue: Optional[str]) -> int:
    total = 0
    for item in used:
        row = item.row
        if venue == "home" and row.home_team == team:
            total += 1
        elif venue == "away" and row.away_team == team:
            total += 1
        elif venue is None and team in (row.home_team, row.away_team):
            total += 1
    return total


def _independent_elo(
    used: Sequence[_Used],
    match: MatchSpec,
    gamma: float = 1.0,
    k_factor: float = 20.0,
    home_points: float = 60.0,
    draw_slope: float = 0.8,
):
    """Replay the filtered rows. Same-day rows already admitted are finished before the fixture."""
    rating: dict[str, float] = {}
    seen: set[str] = set()
    draws = 0
    played = 0
    season_first: dict[str, str] = {}
    for item in used:
        if not item.row.match_date:
            continue
        name = canonical_season_name(match.league, item.row.season)
        if name not in season_first or item.row.match_date < season_first[name]:
            season_first[name] = item.row.match_date
    index = 0
    rows = [item.row for item in used if item.row.match_date]
    while index < len(rows):
        day = rows[index].match_date
        group = []
        while index < len(rows) and rows[index].match_date == day:
            group.append(rows[index])
            index += 1
        if gamma != 1.0 and any(
            season_first.get(canonical_season_name(match.league, row.season)) == day for row in group
        ):
            for team in list(seen):
                rating[team] = 1500.0 + gamma * (rating[team] - 1500.0)
        for row in group:
            rating.setdefault(row.home_team, 1500.0)
            rating.setdefault(row.away_team, 1500.0)
            expected = 1.0 / (1.0 + 10 ** (-((rating[row.home_team] + home_points) - rating[row.away_team]) / 400.0))
            if row.ft_home > row.ft_away:
                score = 1.0
            elif row.ft_home == row.ft_away:
                score = 0.5
                draws += 1
            else:
                score = 0.0
            rating[row.home_team] = rating[row.home_team] + k_factor * (score - expected)
            rating[row.away_team] = rating[row.away_team] + k_factor * ((1.0 - score) - (1.0 - expected))
            seen.add(row.home_team)
            seen.add(row.away_team)
            played += 1
    home_rating = rating[match.home_team] if match.home_team in seen else None
    away_rating = rating[match.away_team] if match.away_team in seen else None
    if home_rating is None or away_rating is None:
        return home_rating, away_rating, None
    base = 0.28 if played < 30 else _clip(draws / played, 0.15, 0.40)
    probs = structural_elo_probs(
        rating[match.home_team],
        rating[match.away_team],
        home_points=home_points,
        draw_base=base,
        draw_slope=draw_slope,
    )
    return rating[match.home_team], rating[match.away_team], probs


def structural_elo_probs(
    elo_home: float,
    elo_away: float,
    *,
    home_points: float = 60.0,
    scale: float = 1.0,
    draw_base: float = 0.28,
    draw_slope: float = 0.8,
) -> dict[str, float]:
    """Same shape as ``elo_model.raw_probs``. ``predict`` does not call this."""
    diff = ((elo_home + home_points) - elo_away) / 400.0
    home_share = 1.0 / (1.0 + 10 ** (-diff * scale))
    draw = draw_base * math.exp(-abs(diff) * draw_slope)
    draw = _clip(draw, 0.05, 0.40)
    return {
        "H": (1.0 - draw) * home_share,
        "D": draw,
        "A": (1.0 - draw) * (1.0 - home_share),
    }


def predict(
    match: MatchSpec,
    historical_data: Sequence[HistoricalMatch],
    experiment: Optional[Experiment] = None,
) -> ProbabilityBundle:
    if type(match) is not MatchSpec:
        raise TypeError("match must be MatchSpec")
    if experiment is not None:
        if type(experiment) is not Experiment:
            raise TypeError("experiment must be Experiment or omitted")
        if experiment.experiment_id in _PRODUCTION_IDS:
            raise ValueError("experiment_id must not reuse a production version")
        if not experiment.experiment_id:
            raise ValueError("experiment_id is required")
    for row in historical_data:
        if type(row) is not HistoricalMatch:
            raise TypeError("historical_data items must be HistoricalMatch")

    strict = bool(experiment and experiment.strict_completed)
    half_life = experiment.half_life_days if experiment else DAY_DECAY_HALF_LIFE
    kappa = experiment.kappa if experiment else 10.0
    epsilon = experiment.epsilon if experiment else ATTACK_CONTRAST
    rho = experiment.rho if experiment else RHO_DEFAULT
    split_venue = bool(experiment and experiment.split_venue)
    split_alpha = bool(experiment and experiment.split_alpha)

    used = _select(match, historical_data, strict)
    flags = _flags(experiment)
    snapshot = _snapshot(experiment)
    sources = {
        "lambda": "app.domain.strength expected_goals and build_weighted_prekick_index",
        "dixon_coles_1x2": "full_grid marginal of build_dixon_coles_matrix; this is PredictMatch.one_x_two",
        "poisson_1x2": "full_grid marginal with rho=0; PredictMatch.one_x_two does not emit this",
        "elo_1x2": "independent replay on the same filtered history; PredictMatch does not emit Elo",
        "handicap_service": "handicap_three_way_probs with TailScoreProxy(9,9); PredictMatch handicap",
        "handicap_full_grid": "each full_grid cell settled on its own score; not the service handicap",
        "tail": "ScoreMatrix.tail_prob after the 0..20 grid is renormalized to 1",
        "htft": "independent_htft; not the full-time Poisson marginal",
        "league_filter": "league_id equality; country is not part of the key",
    }
    compatibility = [
        "Default replay is match_date only: a row enters when its match_date is an earlier calendar day. kickoff_at is not a completion time.",
        "Without result_available_at, a completed row can still enter. That does not verify publication delay.",
        "Strict same-day admission needs a trustworthy completed_at. A publication time alone is not completion, and a missing completion falls back to an earlier date only.",
        "If the history row has a kickoff, completed_at is not earlier than that kickoff. result_available_at is not earlier than completed_at and is a second cutoff.",
        "An as_of cutoff is not later than the fixture kickoff.",
        "Strict mode accepts a same-day row only when completed_at and the fixture kickoff are both timezone-aware and completed_at is earlier. Kickoff, kickoff+90 and kickoff+120 are not completion.",
        "Naive timestamps and mixed zones are excluded. The source match_date is not a verified venue day or UTC day.",
        "Service League rows have no country, so two countries that share league_id are one pool.",
        "Report scripts can merge an empty country by team-name overlap. This function does not.",
        "Walk-forward scoring groups by (country, league) and does not use league_id.",
        "handicap_service assigns the whole 0..8 tail to 9-9. 1x2 does not.",
        "The 0..20 grid is renormalized, so there is no mass beyond 20.",
        "Half-time alpha uses every included league row with a half-time score, not the three-season window.",
        "PredictMatch may replace a short half-time sample with LeagueHtPrior. This function does not.",
        "Elo on this interface is an independent replay. PredictMatch still does not emit Elo. Missing rating stays empty.",
    ]
    history_used = [
        {"match_id": item.row.match_id, "weight_reason": item.reason, "same_day_weight": item.weight_override}
        for item in used
    ]
    base = ProbabilityBundle(
        model_version=PRODUCTION_VERSION if experiment is None else experiment.experiment_id,
        path="default" if experiment is None else "experiment",
        experiment_id=None if experiment is None else experiment.experiment_id,
        parameter_snapshot=snapshot,
        flags=flags,
        probability_status="NO_PROBABILITY",
        elo_1x2=None,
        sources=sources,
        compatibility=compatibility,
        history_used=history_used,
    )
    n_league = len(used)
    n_home = _team_count(used, match.home_team, "home" if split_venue else None)
    n_away = _team_count(used, match.away_team, "away" if split_venue else None)
    # Elo uses this same earlier-league list whether or not the Poisson gate passes.
    gamma = experiment.elo_gamma if experiment else 1.0
    elo_k = experiment.elo_k if experiment else 20.0
    elo_home = experiment.elo_home if experiment else 60.0
    elo_slope = experiment.elo_draw_slope if experiment else 0.8
    elo_h, elo_a, elo_p = _independent_elo(used, match, gamma, elo_k, elo_home, elo_slope)
    base.elo_home_rating = elo_h
    base.elo_away_rating = elo_a
    base.elo_1x2 = elo_p
    if n_league < MIN_LEAGUE or n_home < MIN_TEAM or n_away < MIN_TEAM:
        return base

    starts = [
        (canonical_season_name(match.league, item.row.season), item.row.match_date)
        for item in used
        if item.row.match_date
    ]
    starts.append((canonical_season_name(match.league, match.season), match.match_date))
    window = set(open_seasons(tuple(starts), match.match_date, SEASON_WINDOW))
    weighted_rows = []
    weights: list[float] = []
    for item in used:
        if not item.row.match_date:
            continue
        if canonical_season_name(match.league, item.row.season) not in window:
            continue
        weight = _weight(item, match.match_date, half_life)
        if weight <= 0.0:
            continue
        weighted_rows.append(item.row)
        weights.append(weight)
    priors = estimate_league_priors(
        [(row.ft_home, row.ft_away) for row in weighted_rows],
        weights or None,
    )

    def samples(team: str, venue: Optional[str]) -> tuple[list[MatchSample], list[float]]:
        picked: list[MatchSample] = []
        picked_w: list[float] = []
        for row, weight in zip(weighted_rows, weights):
            if venue == "home" and row.home_team != team:
                continue
            if venue == "away" and row.away_team != team:
                continue
            if row.home_team == team:
                picked.append(MatchSample(row.ft_home, row.ft_away, "home", row.match_date))
                picked_w.append(weight)
            elif row.away_team == team:
                picked.append(MatchSample(row.ft_away, row.ft_home, "away", row.match_date))
                picked_w.append(weight)
        return picked, picked_w

    home_venue = "home" if split_venue else None
    away_venue = "away" if split_venue else None
    home_s, home_w = samples(match.home_team, home_venue)
    away_s, away_w = samples(match.away_team, away_venue)
    home_idx = build_weighted_prekick_index(
        match.home_team, "home", home_s, home_w, league_mu=priors.mu, poisson_k=kappa
    )
    away_idx = build_weighted_prekick_index(
        match.away_team, "away", away_s, away_w, league_mu=priors.mu, poisson_k=kappa
    )
    lh, la = expected_goals(
        home_idx,
        away_idx,
        league_home=priors.home_gpg,
        league_away=priors.away_gpg,
        attack_contrast=epsilon,
    )
    dc = build_dixon_coles_matrix(lh, la, rho=rho, max_goals=8, compute_max=20)
    poisson = build_dixon_coles_matrix(lh, la, rho=0.0, max_goals=8, compute_max=20)
    dc_grid, dc_1x2, dc_totals, dc_tail = _matrix_payload(dc)
    po_grid, po_1x2, po_totals, po_tail = _matrix_payload(poisson)
    alphas = _alphas(used, split_alpha)
    htft = None
    alpha = alpha_home = alpha_away = None
    if alphas is not None:
        alpha_home, alpha_away = alphas
        alpha = alpha_home if alpha_home == alpha_away else None
        model = independent_htft(
            lh,
            la,
            rho=rho,
            alpha_ht=alpha_home if not split_alpha else alpha_home,
        )
        if split_alpha and alpha_home != alpha_away:
            from app.domain.v050_experiment import htft_two_alpha

            htft = htft_two_alpha(lh, la, alpha_home, alpha_away, rho=rho)
        else:
            htft = {key: float(value) for key, value in model.probs.items()}
    base.probability_status = "OK"
    base.lambda_home = lh
    base.lambda_away = la
    base.dixon_coles_1x2 = dc_1x2
    base.poisson_1x2 = po_1x2
    base.dixon_coles_matrix = dc_grid
    base.poisson_matrix = po_grid
    base.dixon_coles_totals = dc_totals
    base.poisson_totals = po_totals
    base.handicap_service = {
        key: float(value) for key, value in handicap_three_way_probs(dc, match.handicap_line).items()
    }
    base.handicap_full_grid = _full_handicap(dc, match.handicap_line)
    base.tail = dc_tail
    base.poisson_tail = po_tail
    base.htft = htft
    base.alpha = alpha
    base.alpha_home = alpha_home
    base.alpha_away = alpha_away
    return base


def _letter(home: int, away: int) -> str:
    if home > away:
        return "H"
    if home < away:
        return "A"
    return "D"


def _log_loss(probs: Optional[dict[str, float]], letter: str) -> Optional[float]:
    if not probs or letter not in probs:
        return None
    return -math.log(max(float(probs[letter]), 1e-15))


def evaluate(prediction: ProbabilityBundle, actual_result: ActualResult) -> dict:
    """Score a finished bundle. Does not recompute λ and does not read odds."""
    if type(prediction) is not ProbabilityBundle or type(actual_result) is not ActualResult:
        raise TypeError("evaluate takes ProbabilityBundle and ActualResult")
    letter = _letter(actual_result.ft_home, actual_result.ft_away)
    total = actual_result.ft_home + actual_result.ft_away
    return {
        "result": letter,
        "total_goals": total,
        "log_loss_dixon_coles": _log_loss(prediction.dixon_coles_1x2, letter),
        "log_loss_poisson": _log_loss(prediction.poisson_1x2, letter),
        "log_loss_elo": _log_loss(prediction.elo_1x2, letter),
        "probability_status": prediction.probability_status,
        "path": prediction.path,
        "experiment_id": prediction.experiment_id,
    }
