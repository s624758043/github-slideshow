"""PredictMatch integration: persistence, reproducibility, value-gate still holds."""

from __future__ import annotations

import shutil
from pathlib import Path

from sqlalchemy import select

from app.adapters.csv_excel import CsvExcelAdapter
from app.adapters.dtos import DataTier, FetchWindow
from app.application.import_service import ImportService
from app.application.predict import PredictMatch
from app.application.value_gate import SIMULATED_DATA_BLOCKED, assert_can_emit_value_conclusion
from app.infrastructure import models as m


def _load_manual_complete(session, fixtures_complete: Path, tmp_path: Path):
    dest = tmp_path / "pred_live"
    shutil.copytree(fixtures_complete, dest)
    adapter = CsvExcelAdapter(dest, force_tier=DataTier.MANUAL)
    ImportService(session).import_bundle(adapter, FetchWindow(), source_path=str(dest))
    return session.scalar(select(m.Match).where(m.Match.external_match_key == "demo_001"))


def test_predict_persists_model_version_and_hash(session, fixtures_complete, tmp_path):
    match = _load_manual_complete(session, fixtures_complete, tmp_path)
    out1 = PredictMatch(session).predict(match.id)
    assert out1.lambda_home > 0 and out1.lambda_away > 0
    assert abs(sum(out1.one_x_two.values()) - 1.0) < 1e-8
    assert abs(sum(out1.htft.values()) - 1.0) < 1e-8
    assert abs(out1.matrix_total - 1.0) < 1e-8
    assert out1.home_sample_size >= 1
    assert out1.away_sample_size >= 1
    assert "underdog_win" in out1.upset

    run = session.get(m.PredictionRun, out1.run_id)
    assert run is not None
    assert run.input_hash == out1.input_hash
    assert run.model_version == out1.model_version
    mv = session.scalar(
        select(m.ModelVersion).where(m.ModelVersion.version_tag == out1.model_version)
    )
    assert mv is not None
    cells = session.scalars(
        select(m.PredictionScoreCell).where(m.PredictionScoreCell.run_id == out1.run_id)
    ).all()
    assert any(c.is_tail == 1 for c in cells)
    assert len(cells) >= 9 * 9

    out2 = PredictMatch(session).predict(match.id)
    assert out2.input_hash == out1.input_hash
    assert out2.run_id == out1.run_id  # idempotent


def test_simulated_predict_research_only_blocks_value(session, fixtures_complete):
    adapter = CsvExcelAdapter(fixtures_complete, force_tier=DataTier.SIMULATED)
    ImportService(session).import_bundle(
        adapter, FetchWindow(), source_path=str(fixtures_complete)
    )
    match = session.scalar(select(m.Match).where(m.Match.external_match_key == "demo_001"))
    out = PredictMatch(session).predict(match.id)
    assert out.research_only is True
    gate = assert_can_emit_value_conclusion(session, match.id)
    assert gate.allowed is False
    assert gate.code == SIMULATED_DATA_BLOCKED


def test_domain_does_not_import_adapters() -> None:
    import app.domain.poisson as poisson
    import app.domain.strength as strength
    import inspect

    for mod in (poisson, strength):
        src = inspect.getsource(mod)
        assert "app.adapters" not in src
