"""BT backtest metric / time-order tests."""

from __future__ import annotations

import pytest

from app.domain.backtest_metrics import (
    BacktestObservation,
    aggregate_metrics,
    assert_time_ordered,
    brier_score,
    log_loss,
)


def test_bt_metrics_basic() -> None:
    rows = [
        BacktestObservation(
            match_id=1,
            kickoff_at="2025-08-01T12:00:00Z",
            feature_cutoff="2025-08-01T12:00:00Z",
            league_code="DEMO",
            venue_perspective="home",
            odds_decimal=1.9,
            p_home=0.5,
            p_draw=0.25,
            p_away=0.25,
            actual="H",
            selected="H",
            selected_odds=1.9,
        ),
        BacktestObservation(
            match_id=2,
            kickoff_at="2025-08-02T12:00:00Z",
            feature_cutoff="2025-08-02T12:00:00Z",
            league_code="DEMO",
            venue_perspective="away",
            odds_decimal=3.0,
            p_home=0.3,
            p_draw=0.3,
            p_away=0.4,
            actual="A",
            selected="A",
            selected_odds=3.0,
        ),
    ]
    metrics = aggregate_metrics(rows)
    assert metrics["overall"]["n"] == 2
    assert "brier" in metrics["overall"]
    assert "log_loss" in metrics["overall"]
    assert "hit_rate" in metrics["overall"]
    assert "by_league" in metrics
    assert "by_venue" in metrics
    assert "by_odds_band" in metrics
    assert metrics["complexity_gate"]["auto_upgrade_model"] is False


def test_bt02_time_order_violation() -> None:
    with pytest.raises(ValueError, match="TIME_ORDER"):
        assert_time_ordered(["2025-08-02", "2025-08-01"])


def test_bt_future_leak_rejected() -> None:
    bad = BacktestObservation(
        match_id=1,
        kickoff_at="2025-08-01T12:00:00Z",
        feature_cutoff="2025-08-02T12:00:00Z",
        league_code="DEMO",
        venue_perspective="home",
        odds_decimal=None,
        p_home=0.3,
        p_draw=0.3,
        p_away=0.4,
        actual="H",
    )
    with pytest.raises(ValueError, match="FUTURE_LEAK"):
        aggregate_metrics([bad])


def test_brier_logloss_finite() -> None:
    assert brier_score(0.5, 0.25, 0.25, "H") >= 0
    assert log_loss(0.5, 0.25, 0.25, "H") > 0
