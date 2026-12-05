"""Import + completeness + value gate integration (DT / DS-06 / DS-07)."""

from __future__ import annotations

import shutil
from pathlib import Path

from sqlalchemy import select

from app.adapters.csv_excel import CsvExcelAdapter
from app.adapters.dtos import DataTier, FetchWindow
from app.application.completeness import AssessCompleteness
from app.application.import_service import ImportService
from app.application.quality import DataQualityService
from app.application.value_gate import (
    INCOMPLETE_DATA,
    SIMULATED_DATA_BLOCKED,
    assert_can_emit_value_conclusion,
    try_emit_analysis_conclusion,
)
from app.infrastructure import models as m


def _import(session, path: Path, *, force_tier: DataTier) -> None:
    adapter = CsvExcelAdapter(path, force_tier=force_tier)
    ImportService(session).import_bundle(adapter, FetchWindow(), source_path=str(path))


def test_sandbox_import_marks_simulated(session, sandbox_dir: Path) -> None:
    _import(session, sandbox_dir, force_tier=DataTier.SIMULATED)
    match = session.scalar(select(m.Match).limit(1))
    assert match is not None
    assert match.data_tier == DataTier.SIMULATED.value


def test_incomplete_blocks_value_conclusion(
    session, fixtures_incomplete: Path, tmp_path: Path
) -> None:
    # Leave fixtures/tests (always simulated); copy to neutral path to assert INCOMPLETE_DATA.
    dest = tmp_path / "incomplete_live"
    shutil.copytree(fixtures_incomplete, dest)
    _import(session, dest, force_tier=DataTier.MANUAL)
    match = session.scalar(select(m.Match).where(m.Match.external_match_key == "inc_001"))
    assert match is not None
    assert match.data_tier == DataTier.MANUAL.value
    report = AssessCompleteness(session).assess(match.id)
    assert report.passed is False
    assert report.rejection_code == INCOMPLETE_DATA
    gate = assert_can_emit_value_conclusion(session, match.id)
    assert gate.allowed is False
    assert gate.code == INCOMPLETE_DATA
    row, gate2 = try_emit_analysis_conclusion(
        session,
        match_id=match.id,
        market_type="jc_sp",
        play_type="1x2",
        selection_key="H",
    )
    assert row is None
    assert gate2.code == INCOMPLETE_DATA


def test_simulated_complete_still_blocked(session, fixtures_complete: Path) -> None:
    _import(session, fixtures_complete, force_tier=DataTier.SIMULATED)
    match = session.scalar(select(m.Match).where(m.Match.external_match_key == "demo_001"))
    assert match is not None
    report = AssessCompleteness(session).assess(match.id)
    assert report.passed is True
    gate = assert_can_emit_value_conclusion(session, match.id)
    assert gate.allowed is False
    assert gate.code == SIMULATED_DATA_BLOCKED


def test_manual_complete_allows_conclusion(session, fixtures_complete: Path, tmp_path: Path) -> None:
    # Copy fixture out of sandbox path markers; force manual tier for gate test.
    dest = tmp_path / "live_like"
    shutil.copytree(fixtures_complete, dest)
    _import(session, dest, force_tier=DataTier.MANUAL)
    match = session.scalar(select(m.Match).where(m.Match.external_match_key == "demo_001"))
    assert match is not None
    assert match.data_tier == DataTier.MANUAL.value
    report = AssessCompleteness(session).assess(match.id)
    assert report.passed is True, report.items
    row, gate = try_emit_analysis_conclusion(
        session,
        match_id=match.id,
        market_type="jc_sp",
        play_type="1x2",
        selection_key="H",
        reason_json='{"note":"test"}',
    )
    assert gate.allowed is True
    assert row is not None
    assert session.get(m.AnalysisConclusion, row.id) is not None


def test_data_quality_summary(session, fixtures_complete: Path) -> None:
    _import(session, fixtures_complete, force_tier=DataTier.SIMULATED)
    summary = DataQualityService(session).summarize()
    assert summary.match_count >= 1
    assert summary.by_tier.get("simulated", 0) >= 1
