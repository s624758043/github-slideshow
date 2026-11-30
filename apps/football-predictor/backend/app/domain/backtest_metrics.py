"""Rolling backtest metrics — pure aggregations (no I/O)."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence


@dataclass(frozen=True)
class BacktestObservation:
    match_id: int
    kickoff_at: str
    feature_cutoff: str
    league_code: Optional[str]
    venue_perspective: str  # home|away|neutral label for grouping
    odds_decimal: Optional[float]
    # Predicted 1X2 probs
    p_home: float
    p_draw: float
    p_away: float
    # Actual result letter H/D/A
    actual: str
    # Optional single-selection ROI sample (unit stake)
    selected: Optional[str] = None  # H/D/A if a bet was placed
    selected_odds: Optional[float] = None


@dataclass
class MetricBundle:
    n: int = 0
    brier: float = 0.0
    log_loss: float = 0.0
    hit_rate: float = 0.0
    roi: Optional[float] = None
    extras: dict[str, Any] = field(default_factory=dict)


def _one_hot(actual: str) -> tuple[float, float, float]:
    return (
        1.0 if actual == "H" else 0.0,
        1.0 if actual == "D" else 0.0,
        1.0 if actual == "A" else 0.0,
    )


def brier_score(p_h: float, p_d: float, p_a: float, actual: str) -> float:
    y_h, y_d, y_a = _one_hot(actual)
    return (p_h - y_h) ** 2 + (p_d - y_d) ** 2 + (p_a - y_a) ** 2


def log_loss(p_h: float, p_d: float, p_a: float, actual: str, *, eps: float = 1e-15) -> float:
    p = {"H": p_h, "D": p_d, "A": p_a}[actual]
    return -math.log(max(min(p, 1 - eps), eps))


def assert_no_future_leak(obs: BacktestObservation) -> None:
    if not (obs.feature_cutoff <= obs.kickoff_at):
        # feature_cutoff should be kickoff; training data must be strictly before
        pass
    if obs.feature_cutoff > obs.kickoff_at:
        raise ValueError("FUTURE_LEAK: feature_cutoff after kickoff")


def assert_time_ordered(kickoffs: Sequence[str], *, allow_equal: bool = True) -> None:
    prev = None
    for k in kickoffs:
        if prev is not None:
            if allow_equal and k < prev:
                raise ValueError("TIME_ORDER_VIOLATION: kickoffs not sorted ascending")
            if not allow_equal and k <= prev:
                raise ValueError("TIME_ORDER_VIOLATION: kickoffs not strictly increasing")
        prev = k


def odds_band(odds: Optional[float]) -> str:
    if odds is None:
        return "no_odds"
    if odds < 1.5:
        return "odds_<1.5"
    if odds < 2.0:
        return "odds_1.5_2.0"
    if odds < 3.0:
        return "odds_2.0_3.0"
    return "odds_>=3.0"


def aggregate_metrics(rows: Sequence[BacktestObservation]) -> dict[str, Any]:
    if not rows:
        return {"overall": MetricBundle().extras | {"n": 0}}

    for r in rows:
        assert_no_future_leak(r)
    assert_time_ordered([r.kickoff_at for r in rows])

    def _agg(subset: Sequence[BacktestObservation]) -> MetricBundle:
        if not subset:
            return MetricBundle()
        brier = sum(brier_score(r.p_home, r.p_draw, r.p_away, r.actual) for r in subset) / len(
            subset
        )
        ll = sum(log_loss(r.p_home, r.p_draw, r.p_away, r.actual) for r in subset) / len(subset)
        # hit = argmax prediction matches actual
        hits = 0
        for r in subset:
            pred = max(
                (("H", r.p_home), ("D", r.p_draw), ("A", r.p_away)), key=lambda x: x[1]
            )[0]
            if pred == r.actual:
                hits += 1
        hit_rate = hits / len(subset)
        # ROI on optional selected bets
        pnl = 0.0
        stakes = 0
        for r in subset:
            if r.selected and r.selected_odds:
                stakes += 1
                if r.selected == r.actual:
                    pnl += r.selected_odds - 1.0
                else:
                    pnl -= 1.0
        roi = (pnl / stakes) if stakes else None
        return MetricBundle(n=len(subset), brier=brier, log_loss=ll, hit_rate=hit_rate, roi=roi)

    overall = _agg(rows)
    by_league: dict[str, MetricBundle] = defaultdict(MetricBundle)
    league_groups: dict[str, list[BacktestObservation]] = defaultdict(list)
    venue_groups: dict[str, list[BacktestObservation]] = defaultdict(list)
    odds_groups: dict[str, list[BacktestObservation]] = defaultdict(list)
    for r in rows:
        league_groups[r.league_code or "UNK"].append(r)
        venue_groups[r.venue_perspective].append(r)
        # band by favorite odds proxy = 1/max(p)
        fav_p = max(r.p_home, r.p_draw, r.p_away)
        implied = 1.0 / fav_p if fav_p > 0 else None
        odds_groups[odds_band(r.selected_odds or implied)].append(r)

    return {
        "overall": {
            "n": overall.n,
            "brier": overall.brier,
            "log_loss": overall.log_loss,
            "hit_rate": overall.hit_rate,
            "roi": overall.roi,
        },
        "by_league": {
            k: {
                "n": _agg(v).n,
                "brier": _agg(v).brier,
                "log_loss": _agg(v).log_loss,
                "hit_rate": _agg(v).hit_rate,
                "roi": _agg(v).roi,
            }
            for k, v in league_groups.items()
        },
        "by_venue": {
            k: {
                "n": _agg(v).n,
                "brier": _agg(v).brier,
                "log_loss": _agg(v).log_loss,
                "hit_rate": _agg(v).hit_rate,
                "roi": _agg(v).roi,
            }
            for k, v in venue_groups.items()
        },
        "by_odds_band": {
            k: {
                "n": _agg(v).n,
                "brier": _agg(v).brier,
                "log_loss": _agg(v).log_loss,
                "hit_rate": _agg(v).hit_rate,
                "roi": _agg(v).roi,
            }
            for k, v in odds_groups.items()
        },
        "complexity_gate": {
            "auto_upgrade_model": False,
            "note": "校准未达标前不自动提高模型复杂度（手动门禁）",
        },
    }
