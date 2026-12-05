"""M3 integration: value gate, backtest time split, staking/parlay empty paths."""

from __future__ import annotations

import shutil
from pathlib import Path

from sqlalchemy import select

from app.adapters.csv_excel import CsvExcelAdapter
from app.adapters.dtos import DataTier, FetchWindow, MarketType
from app.application.backtest import RunBacktest
from app.application.evaluate_value import EvaluateValue
from app.application.import_service import ImportService
from app.application.parlay_service import ParlayService
from app.application.staking_service import StakingService
from app.domain.value import MARKET_MIXED, assert_single_market
from app.infrastructure import models as m
import pytest


def _import_manual(session, fixtures_complete: Path, tmp_path: Path):
    dest = tmp_path / "m3_live"
    shutil.copytree(fixtures_complete, dest)
    ImportService(session).import_bundle(
        CsvExcelAdapter(dest, force_tier=DataTier.MANUAL),
        FetchWindow(),
        source_path=str(dest),
    )


def test_value_simulated_blocked(session, fixtures_complete):
    ImportService(session).import_bundle(
        CsvExcelAdapter(fixtures_complete, force_tier=DataTier.SIMULATED),
        FetchWindow(),
        source_path=str(fixtures_complete),
    )
    match = session.scalar(select(m.Match).where(m.Match.external_match_key == "demo_001"))
    out = EvaluateValue(session).evaluate(match.id, market_type="jc_sp", persist=True)
    assert out.allowed is False
    assert out.research_only is True
    assert out.positive == []
    assert session.scalars(select(m.ValueEval)).first() is None


def test_value_manual_and_no_suitable(session, fixtures_complete, tmp_path):
    _import_manual(session, fixtures_complete, tmp_path)
    match = session.scalar(select(m.Match).where(m.Match.external_match_key == "demo_001"))
    # Force tiny probs via absurdly short odds only — still may have positive EV.
    # Add a second market overseas row and ensure mixed detection helper works.
    session.add(
        m.Odds(
            match_id=match.id,
            market_type=MarketType.OVERSEAS.value,
            play_type="1x2",
            selection_key="H",
            odds_decimal=1.01,
            collected_at="2025-11-29T09:00:00Z",
            source_name="csv:overseas",
            data_tier=DataTier.MANUAL.value,
            data_status="ok",
        )
    )
    session.commit()
    with pytest.raises(ValueError, match=MARKET_MIXED):
        assert_single_market(["jc_sp", "overseas"])

    # Evaluate jc_sp lane only
    out = EvaluateValue(session).evaluate(match.id, market_type="jc_sp", min_ev=10.0)
    assert out.code == "NO_SUITABLE_OPPORTUNITY"
    assert out.positive == []
    assert "没有合适机会" in out.message


def test_backtest_rolling_no_fabricate(session, fixtures_complete):
    ImportService(session).import_bundle(
        CsvExcelAdapter(fixtures_complete, force_tier=DataTier.SIMULATED),
        FetchWindow(),
        source_path=str(fixtures_complete),
    )
    strict = RunBacktest(session).run(persist=False)
    assert strict.metrics["skipped_no_probability"] >= 1
    out = RunBacktest(session, params={"min_venue_samples": 0}).run(persist=True)
    assert out.n_rows >= 3
    assert out.metrics["overall"]["n"] == out.n_rows
    assert "disclaimer" in out.metrics
    # Official calibration refused when simulated present
    refused = RunBacktest(session).run(require_official_for_calibration=True, persist=False)
    assert refused.n_rows == 0
    assert "simulated" in refused.message


def test_parlay_and_staking_empty_when_no_edge(session, fixtures_complete, tmp_path):
    _import_manual(session, fixtures_complete, tmp_path)
    match = session.scalar(select(m.Match).where(m.Match.external_match_key == "demo_001"))
    parlays = ParlayService(session).generate_from_matches([match.id], min_ev=10.0)
    assert parlays.plans == []
    assert parlays.code == "NO_SUITABLE_OPPORTUNITY"

    staking = StakingService(session).allocate(
        [{"key": "x", "prob": 0.2, "odds_decimal": 2.0, "ev": -0.6}],
        bankroll=1000,
        reserve=100,
    )
    assert staking.result["warning_code"] == "NO_POSITIVE_EV"
    assert staking.result["allocations"] == []
