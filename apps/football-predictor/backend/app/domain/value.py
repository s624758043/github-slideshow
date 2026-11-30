"""Single-market value / Fair Odds / EV — pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Sequence

ALLOWED_MARKETS = frozenset({"jc_sp", "overseas", "exchange"})

MARKET_MIXED = "MARKET_MIXED"
NO_POSITIVE_EV = "NO_POSITIVE_EV"
NO_SUITABLE_OPPORTUNITY = "NO_SUITABLE_OPPORTUNITY"


@dataclass(frozen=True)
class ValueQuote:
    market_type: str
    play_type: str
    selection_key: str
    model_prob: float
    odds_decimal: float
    fair_odds: float
    ev: float
    breakeven_prob: float
    positive_ev: bool


def fair_odds(prob: float) -> float:
    if prob <= 0:
        raise ValueError("prob must be > 0 for fair odds")
    return 1.0 / prob


def expected_value(prob: float, odds_decimal: float) -> float:
    """EV = p * o - 1 (net return per unit stake)."""
    return prob * odds_decimal - 1.0


def breakeven_prob(odds_decimal: float) -> float:
    if odds_decimal <= 0:
        raise ValueError("odds must be > 0")
    return 1.0 / odds_decimal


def identity_calibrate(prob: float) -> float:
    return prob


def assert_single_market(market_types: Sequence[str]) -> str:
    uniq = {m for m in market_types}
    if len(uniq) != 1:
        raise ValueError(MARKET_MIXED)
    return next(iter(uniq))


def evaluate_selection(
    *,
    market_type: str,
    play_type: str,
    selection_key: str,
    model_prob: float,
    odds_decimal: float,
    calibrate: Callable[[float], float] = identity_calibrate,
    min_ev: float = 0.0,
) -> ValueQuote:
    if market_type not in ALLOWED_MARKETS:
        raise ValueError(f"unknown market_type: {market_type}")
    p = calibrate(model_prob)
    if not (0.0 < p <= 1.0):
        raise ValueError("calibrated prob out of range")
    fo = fair_odds(p)
    ev = expected_value(p, odds_decimal)
    be = breakeven_prob(odds_decimal)
    return ValueQuote(
        market_type=market_type,
        play_type=play_type,
        selection_key=selection_key,
        model_prob=p,
        odds_decimal=odds_decimal,
        fair_odds=fo,
        ev=ev,
        breakeven_prob=be,
        positive_ev=ev > min_ev,
    )


def filter_positive_ev(
    quotes: Sequence[ValueQuote], *, min_ev: float = 0.0
) -> tuple[list[ValueQuote], Optional[str]]:
    """Return positive-EV quotes only. Never pad with low-value fillers."""
    pos = [q for q in quotes if q.ev > min_ev]
    if not pos:
        return [], NO_SUITABLE_OPPORTUNITY
    return pos, None
