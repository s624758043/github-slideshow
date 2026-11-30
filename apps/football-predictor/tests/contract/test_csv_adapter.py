"""Adapter contract tests DS-01 .. DS-08 (M1 subset)."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from app.adapters.csv_excel import AdapterError, CsvExcelAdapter
from app.adapters.dtos import DataTier, FetchWindow, MarketType


def test_ds01_provenance_present(fixtures_complete: Path) -> None:
    adapter = CsvExcelAdapter(fixtures_complete)
    matches = adapter.fetch_matches(FetchWindow())
    assert matches
    for m in matches:
        m.provenance.require_complete()
        assert m.provenance.source_name
        assert m.provenance.collected_at


def test_ds02_sandbox_forced_simulated(sandbox_dir: Path) -> None:
    adapter = CsvExcelAdapter(sandbox_dir)
    matches = adapter.fetch_matches(FetchWindow())
    assert matches
    assert all(m.provenance.data_tier == DataTier.SIMULATED for m in matches)


def test_ds02_fixtures_tests_simulated(fixtures_complete: Path) -> None:
    adapter = CsvExcelAdapter(fixtures_complete)
    assert adapter.fetch_matches(FetchWindow())[0].provenance.data_tier == DataTier.SIMULATED


def test_ds03_odds_single_market(fixtures_complete: Path) -> None:
    adapter = CsvExcelAdapter(fixtures_complete)
    odds = adapter.fetch_odds(FetchWindow(), MarketType.JC_SP)
    assert odds
    assert all(o.market_type == MarketType.JC_SP for o in odds)
    overseas = adapter.fetch_odds(FetchWindow(), MarketType.OVERSEAS)
    assert overseas == []


def test_ds04_missing_column_raises(tmp_path: Path) -> None:
    bad = tmp_path / "matches.csv"
    bad.write_text("kickoff_at,home_team_key\n2025-01-01T00:00:00Z,a\n", encoding="utf-8")
    adapter = CsvExcelAdapter(tmp_path, force_tier=DataTier.MANUAL)
    with pytest.raises(AdapterError, match="missing column"):
        adapter.fetch_matches(FetchWindow())


def test_ds04_results_do_not_fabricate_goals(tmp_path: Path) -> None:
    (tmp_path / "results.csv").write_text(
        "external_match_key,source_name,collected_at\nm1,csv:x,2025-01-01T00:00:00Z\n",
        encoding="utf-8",
    )
    adapter = CsvExcelAdapter(tmp_path, force_tier=DataTier.MANUAL)
    with pytest.raises(AdapterError, match="missing column"):
        adapter.fetch_results(FetchWindow())


def test_ds05_injury_unknown_confirm(tmp_path: Path) -> None:
    (tmp_path / "injuries.csv").write_text(
        "team_key,player_name,source_name,collected_at\n"
        "alpha,Player A,csv:inj,2025-01-01T00:00:00Z\n",
        encoding="utf-8",
    )
    adapter = CsvExcelAdapter(tmp_path, force_tier=DataTier.MANUAL)
    rows = adapter.fetch_injuries(FetchWindow())
    assert rows[0].confirm_state.value == "unknown"


def test_ds08_adapter_does_not_import_domain_poisson() -> None:
    # Ensure adapters package modules do not depend on prediction domain.
    adapters_mod = importlib.import_module("app.adapters.csv_excel")
    src = Path(adapters_mod.__file__).read_text(encoding="utf-8")
    assert "domain.poisson" not in src
    assert "app.domain" not in src
    # Adapter import graph must stay free of domain (even though M2 domain exists).
    import app.adapters as adapters_pkg

    assert "app.domain" not in getattr(adapters_pkg, "__dict__", {})
