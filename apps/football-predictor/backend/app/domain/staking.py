"""Bankroll allocation — fractional Kelly with reserves and caps."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from app.domain.value import NO_POSITIVE_EV, NO_SUITABLE_OPPORTUNITY


@dataclass(frozen=True)
class StakeOpportunity:
    key: str
    prob: float
    odds_decimal: float
    ev: float
    match_id: Optional[int] = None
    kickoff_day: Optional[str] = None  # YYYY-MM-DD


@dataclass
class StakeAllocation:
    key: str
    stake: float
    kelly_full: float
    kelly_fractional: float
    match_id: Optional[int] = None


@dataclass
class StakingPlanResult:
    allocations: list[StakeAllocation] = field(default_factory=list)
    total_stake: float = 0.0
    warning_code: Optional[str] = None
    message: str = "ok"
    notes: list[str] = field(default_factory=list)


def kelly_fraction(prob: float, odds_decimal: float) -> float:
    """f* = (p(o-1) - (1-p)) / (o-1) = (p*o - 1)/(o-1)."""
    if odds_decimal <= 1.0:
        return 0.0
    edge = prob * odds_decimal - 1.0
    if edge <= 0:
        return 0.0
    return edge / (odds_decimal - 1.0)


def allocate_bankroll(
    opportunities: Sequence[StakeOpportunity],
    *,
    bankroll: float,
    reserve: float = 0.0,
    max_stake_pct: float = 0.05,
    kelly_fraction_q: float = 0.25,
    max_per_match: Optional[float] = None,
    max_per_day: Optional[float] = None,
    fixed_stake: Optional[float] = None,
) -> StakingPlanResult:
    if bankroll <= 0:
        raise ValueError("bankroll must be positive")
    if reserve < 0 or reserve >= bankroll:
        raise ValueError("reserve must satisfy 0 <= reserve < bankroll")
    if not (0 < kelly_fraction_q <= 1):
        raise ValueError("kelly_fraction_q must be in (0, 1]")

    deployable = bankroll - reserve
    positive = [o for o in opportunities if o.ev > 0 and o.prob > 0]
    if not positive:
        return StakingPlanResult(
            allocations=[],
            total_stake=0.0,
            warning_code=NO_POSITIVE_EV,
            message="没有合适机会：无正期望选项，不分配仓位",
            notes=[NO_SUITABLE_OPPORTUNITY],
        )

    # Sort by EV descending — never pad with negative EV to spend budget
    positive = sorted(positive, key=lambda o: o.ev, reverse=True)
    remaining = deployable
    day_used: dict[str, float] = {}
    match_used: dict[int, float] = {}
    allocs: list[StakeAllocation] = []
    cap_pct = max_stake_pct * bankroll

    for opp in positive:
        if remaining <= 0:
            break
        full = kelly_fraction(opp.prob, opp.odds_decimal)
        frac = full * kelly_fraction_q
        if fixed_stake is not None:
            stake = min(fixed_stake, remaining, cap_pct)
        else:
            stake = min(frac * bankroll, remaining, cap_pct)
        if max_per_match is not None and opp.match_id is not None:
            used = match_used.get(opp.match_id, 0.0)
            stake = min(stake, max(0.0, max_per_match - used))
        if max_per_day is not None and opp.kickoff_day:
            used = day_used.get(opp.kickoff_day, 0.0)
            stake = min(stake, max(0.0, max_per_day - used))
        if stake <= 1e-12:
            continue
        allocs.append(
            StakeAllocation(
                key=opp.key,
                stake=stake,
                kelly_full=full,
                kelly_fractional=frac,
                match_id=opp.match_id,
            )
        )
        remaining -= stake
        if opp.match_id is not None:
            match_used[opp.match_id] = match_used.get(opp.match_id, 0.0) + stake
        if opp.kickoff_day:
            day_used[opp.kickoff_day] = day_used.get(opp.kickoff_day, 0.0) + stake

    total = sum(a.stake for a in allocs)
    if total > deployable + 1e-9:
        raise AssertionError("total stake exceeds deployable")
    return StakingPlanResult(
        allocations=allocs,
        total_stake=total,
        warning_code=None,
        message="ok",
        notes=[
            f"kelly_fraction_q={kelly_fraction_q}",
            "default uses fractional Kelly (not full Kelly)",
            "negative-EV options excluded",
        ],
    )
