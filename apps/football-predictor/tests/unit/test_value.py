"""OD-01 .. OD-04 value / fair odds tests."""

from __future__ import annotations

import pytest

from app.domain.value import (
    MARKET_MIXED,
    assert_single_market,
    breakeven_prob,
    evaluate_selection,
    expected_value,
    fair_odds,
    filter_positive_ev,
    identity_calibrate,
)


def test_od01_fair_odds_ev_breakeven() -> None:
    p, o = 0.4, 3.0
    assert fair_odds(p) == pytest.approx(2.5)
    assert expected_value(p, o) == pytest.approx(0.2)
    assert breakeven_prob(o) == pytest.approx(1 / 3)
    q = evaluate_selection(
        market_type="jc_sp",
        play_type="1x2",
        selection_key="H",
        model_prob=p,
        odds_decimal=o,
    )
    assert q.fair_odds == pytest.approx(2.5)
    assert q.ev == pytest.approx(0.2)
    assert q.positive_ev is True


def test_od02_od03_market_mixed() -> None:
    with pytest.raises(ValueError, match=MARKET_MIXED):
        assert_single_market(["jc_sp", "overseas"])
    assert assert_single_market(["jc_sp", "jc_sp"]) == "jc_sp"


def test_od04_calibration_changes_ev() -> None:
    def boost(p: float) -> float:
        return min(0.99, p + 0.1)

    q0 = evaluate_selection(
        market_type="jc_sp",
        play_type="1x2",
        selection_key="H",
        model_prob=0.4,
        odds_decimal=2.5,
        calibrate=identity_calibrate,
    )
    q1 = evaluate_selection(
        market_type="jc_sp",
        play_type="1x2",
        selection_key="H",
        model_prob=0.4,
        odds_decimal=2.5,
        calibrate=boost,
    )
    assert q1.ev != q0.ev


def test_filter_no_positive_does_not_pad() -> None:
    neg = evaluate_selection(
        market_type="overseas",
        play_type="1x2",
        selection_key="A",
        model_prob=0.2,
        odds_decimal=2.0,
    )
    pos, code = filter_positive_ev([neg])
    assert pos == []
    assert code == "NO_SUITABLE_OPPORTUNITY"
