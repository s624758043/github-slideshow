"""Parlay combination helpers — independence approximation with correlation flags."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Literal, Optional, Sequence

ParlayType = Literal["2x1", "3x1", "6x1", "mixed"]


@dataclass(frozen=True)
class ParlayLeg:
    match_id: int
    jc_match_no: Optional[str]
    play_type: str
    selection_key: str
    odds_decimal: float
    model_prob: float
    kickoff_at: Optional[str] = None
    league_code: Optional[str] = None
    home_team_id: Optional[int] = None
    away_team_id: Optional[int] = None
    ev: Optional[float] = None


@dataclass
class ParlayPlan:
    parlay_type: str
    legs: list[ParlayLeg]
    combined_odds: float
    combined_prob: float  # independence product
    combined_ev: float
    correlation_risks: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def required_legs(parlay_type: ParlayType) -> Optional[int]:
    return {"2x1": 2, "3x1": 3, "6x1": 6, "mixed": None}[parlay_type]


def validate_legs(legs: Sequence[ParlayLeg]) -> list[str]:
    errors: list[str] = []
    seen_matches: dict[int, list[str]] = {}
    for leg in legs:
        if not leg.jc_match_no or not str(leg.jc_match_no).strip():
            errors.append(f"match {leg.match_id}: missing jc_match_no")
        seen_matches.setdefault(leg.match_id, []).append(leg.selection_key)
    for mid, sels in seen_matches.items():
        if len(sels) > 1:
            errors.append(f"match {mid}: mutually exclusive selections in same parlay {sels}")
    return errors


def correlation_risks(legs: Sequence[ParlayLeg]) -> list[str]:
    risks: list[str] = []
    # Same kickoff day
    days = [((leg.kickoff_at or "")[:10], leg.match_id) for leg in legs]
    day_map: dict[str, list[int]] = {}
    for day, mid in days:
        if day:
            day_map.setdefault(day, []).append(mid)
    for day, mids in day_map.items():
        if len(set(mids)) >= 2:
            risks.append(f"same_day:{day}:{sorted(set(mids))}")
    # Shared team
    teams: dict[int, list[int]] = {}
    for leg in legs:
        for tid in (leg.home_team_id, leg.away_team_id):
            if tid is not None:
                teams.setdefault(tid, []).append(leg.match_id)
    for tid, mids in teams.items():
        if len(set(mids)) >= 2:
            risks.append(f"shared_team:{tid}:{sorted(set(mids))}")
    # Same league same day already covered; flag same league multi
    leagues = [leg.league_code for leg in legs if leg.league_code]
    if len(leagues) >= 2 and len(set(leagues)) == 1 and len(legs) >= 2:
        risks.append(f"same_league:{leagues[0]}")
    return risks


def combine_independent(legs: Sequence[ParlayLeg]) -> tuple[float, float, float]:
    """Independence assumption: P=∏p_i, O=∏o_i, EV=P*O-1."""
    if not legs:
        raise ValueError("empty legs")
    prob = 1.0
    odds = 1.0
    for leg in legs:
        prob *= leg.model_prob
        odds *= leg.odds_decimal
    return odds, prob, prob * odds - 1.0


def build_parlay(parlay_type: ParlayType, legs: Sequence[ParlayLeg]) -> ParlayPlan:
    n = required_legs(parlay_type)
    if n is not None and len(legs) != n:
        raise ValueError(f"{parlay_type} requires exactly {n} legs, got {len(legs)}")
    if parlay_type == "mixed" and len(legs) < 2:
        raise ValueError("mixed parlay requires at least 2 legs")
    errs = validate_legs(legs)
    if errs:
        raise ValueError("; ".join(errs))
    odds, prob, ev = combine_independent(legs)
    return ParlayPlan(
        parlay_type=parlay_type,
        legs=list(legs),
        combined_odds=odds,
        combined_prob=prob,
        combined_ev=ev,
        correlation_risks=correlation_risks(legs),
        notes=["combined_prob uses independence product approximation"],
    )


def generate_parlays(
    candidates: Sequence[ParlayLeg],
    *,
    parlay_types: Sequence[ParlayType] = ("2x1", "3x1", "6x1"),
    min_ev: float = 0.0,
    max_plans: int = 50,
) -> list[ParlayPlan]:
    """Generate parlays from positive-EV-ish candidates. Empty if none suitable."""
    # Deduplicate by match keeping highest EV
    best: dict[int, ParlayLeg] = {}
    for leg in candidates:
        if leg.jc_match_no is None or not str(leg.jc_match_no).strip():
            continue
        if leg.ev is not None and leg.ev <= min_ev:
            continue
        prev = best.get(leg.match_id)
        if prev is None or (leg.ev or -1) > (prev.ev or -1):
            best[leg.match_id] = leg
    pool = list(best.values())
    if not pool:
        return []

    plans: list[ParlayPlan] = []
    for ptype in parlay_types:
        n = required_legs(ptype)
        if n is None:
            continue
        if len(pool) < n:
            continue
        for combo in combinations(pool, n):
            try:
                plan = build_parlay(ptype, combo)
            except ValueError:
                continue
            if plan.combined_ev > min_ev:
                plans.append(plan)
            if len(plans) >= max_plans:
                return sorted(plans, key=lambda p: p.combined_ev, reverse=True)
    return sorted(plans, key=lambda p: p.combined_ev, reverse=True)
