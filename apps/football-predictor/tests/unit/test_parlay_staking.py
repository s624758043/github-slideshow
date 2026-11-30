"""PL / ST parlay and staking tests."""

from __future__ import annotations

import pytest

from app.domain.parlay import ParlayLeg, build_parlay, combine_independent, generate_parlays
from app.domain.staking import StakeOpportunity, allocate_bankroll, kelly_fraction
from app.domain.value import NO_POSITIVE_EV


def _leg(mid: int, sel: str, p: float, o: float, *, jc: str = "周一001", **kw) -> ParlayLeg:
    return ParlayLeg(
        match_id=mid,
        jc_match_no=jc,
        play_type="1x2",
        selection_key=sel,
        odds_decimal=o,
        model_prob=p,
        ev=p * o - 1,
        **kw,
    )


def test_pl01_leg_counts() -> None:
    legs = [_leg(1, "H", 0.5, 2.1, jc="一001"), _leg(2, "A", 0.4, 2.5, jc="一002")]
    plan = build_parlay("2x1", legs)
    assert len(plan.legs) == 2
    with pytest.raises(ValueError):
        build_parlay("3x1", legs)


def test_pl02_mutual_exclusion() -> None:
    with pytest.raises(ValueError, match="mutually exclusive"):
        build_parlay(
            "2x1",
            [_leg(1, "H", 0.5, 2.0, jc="a"), _leg(1, "A", 0.4, 3.0, jc="a")],
        )


def test_pl03_independence_product() -> None:
    legs = [_leg(1, "H", 0.5, 2.0, jc="a"), _leg(2, "D", 0.3, 3.0, jc="b")]
    odds, prob, ev = combine_independent(legs)
    assert odds == pytest.approx(6.0)
    assert prob == pytest.approx(0.15)
    assert ev == pytest.approx(0.15 * 6 - 1)


def test_pl04_missing_jc_rejected() -> None:
    with pytest.raises(ValueError, match="jc_match_no"):
        build_parlay("2x1", [_leg(1, "H", 0.5, 2.0, jc=""), _leg(2, "A", 0.4, 2.2, jc="b")])


def test_pl05_empty_candidates() -> None:
    assert generate_parlays([]) == []


def test_correlation_risk_flagged() -> None:
    plan = build_parlay(
        "2x1",
        [
            _leg(1, "H", 0.5, 2.0, jc="a", kickoff_at="2025-11-30T12:00:00Z", league_code="DEMO"),
            _leg(2, "A", 0.4, 2.5, jc="b", kickoff_at="2025-11-30T15:00:00Z", league_code="DEMO"),
        ],
    )
    assert any(r.startswith("same_day") for r in plan.correlation_risks)


def test_st01_no_positive_ev() -> None:
    res = allocate_bankroll(
        [StakeOpportunity(key="x", prob=0.2, odds_decimal=2.0, ev=-0.6)],
        bankroll=1000,
        reserve=100,
    )
    assert res.warning_code == NO_POSITIVE_EV
    assert res.allocations == []
    assert "没有合适机会" in res.message


def test_st02_fractional_kelly_and_caps() -> None:
    full = kelly_fraction(0.55, 2.2)
    res = allocate_bankroll(
        [StakeOpportunity(key="y", prob=0.55, odds_decimal=2.2, ev=0.55 * 2.2 - 1, match_id=1)],
        bankroll=1000,
        reserve=200,
        kelly_fraction_q=0.25,
        max_stake_pct=0.05,
    )
    assert res.allocations
    a = res.allocations[0]
    assert a.kelly_fractional == pytest.approx(full * 0.25)
    assert a.stake <= 0.05 * 1000 + 1e-9
    assert a.stake <= a.kelly_full * 1000 + 1e-9


def test_st03_total_within_deployable() -> None:
    res = allocate_bankroll(
        [
            StakeOpportunity(key="a", prob=0.6, odds_decimal=2.0, ev=0.2, match_id=1, kickoff_day="2025-11-30"),
            StakeOpportunity(key="b", prob=0.55, odds_decimal=2.1, ev=0.155, match_id=2, kickoff_day="2025-11-30"),
        ],
        bankroll=1000,
        reserve=400,
        max_stake_pct=0.5,
        kelly_fraction_q=1.0,
        max_per_day=100,
    )
    assert res.total_stake <= 600 + 1e-9
    assert res.total_stake <= 100 + 1e-9


def test_st04_invalid_bankroll() -> None:
    with pytest.raises(ValueError):
        allocate_bankroll([], bankroll=0)
    with pytest.raises(ValueError):
        allocate_bankroll([], bankroll=-1)
