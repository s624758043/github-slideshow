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
    assert out1.probability_status == "OK"
    assert out1.htft_status == "OK"
    assert abs(sum(out1.htft.values()) - 1.0) < 1e-8
    assert abs(sum(out1.correct_score.values()) - 1.0) < 1e-8
    assert len(out1.correct_score) == 31
    assert list(out1.totals)[-1] == "7+"
    assert out1.one_x_two_calibrated["method"] == "none"
    assert out1.param_selection["pool"] == "league"
    assert out1.param_selection["lambda_source"] == "own_model"
    assert out1.param_selection["reason"]
    assert abs(out1.matrix_total - 1.0) < 1e-8
    assert out1.home_sample_size >= 1
    assert out1.away_sample_size >= 1
    assert "underdog_win" in out1.upset
    assert out1.published["poisson"]["max_cell"]["score"]
    assert out1.published["negative_binomial"]["replaces_poisson"] is False
    assert len(out1.published["poisson"]["top_cells"]) == 8
    assert set(out1.published["poisson"]["total_goals"]["p"]) == {"0", "1", "2", "3", "4", "5+"}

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


def test_htft_available_with_enough_ht_samples(session, fixtures_complete, tmp_path):
    match = _load_manual_complete(session, fixtures_complete, tmp_path)
    out = PredictMatch(session, params={"min_ht_samples": 3}).predict(match.id)
    assert out.htft_status == "OK"
    assert abs(sum(out.htft.values()) - 1.0) < 1e-8
    assert 0.30 <= out.param_selection["alpha_ht"] <= 0.60


def test_no_probability_when_venue_samples_short(session, fixtures_complete, tmp_path):
    match = _load_manual_complete(session, fixtures_complete, tmp_path)
    out = PredictMatch(session, params={"min_venue_samples": 10}).predict(match.id)
    assert out.probability_status == "NO_PROBABILITY"
    assert out.one_x_two == {} and out.run_id is None
    assert out.market_probs("1x2") is None
    assert "低于门槛" in out.probability_reason


def test_temperature_only_changes_calibrated_1x2(session, fixtures_complete, tmp_path):
    match = _load_manual_complete(session, fixtures_complete, tmp_path)
    raw = PredictMatch(session).predict(match.id)
    cal = PredictMatch(session, params={"temperature_1x2": 1.3}).predict(match.id)
    assert cal.one_x_two == raw.one_x_two
    assert cal.correct_score == raw.correct_score
    assert cal.one_x_two_calibrated["method"] == "temperature"
    assert cal.one_x_two_calibrated["probs"] != raw.one_x_two


def test_htft_not_available_without_ht_samples(session, fixtures_complete, tmp_path):
    match = _load_manual_complete(session, fixtures_complete, tmp_path)
    out = PredictMatch(session, params={"min_ht_samples": 10_000}).predict(match.id)
    assert out.probability_status == "OK"
    assert out.htft_status == "NOT_AVAILABLE" and out.htft == {}
    assert out.market_probs("htft") is None
    assert "不拼造" in out.htft_reason


def test_no_cross_league_samples(session, fixtures_complete, tmp_path):
    match = _load_manual_complete(session, fixtures_complete, tmp_path)
    out = PredictMatch(session, params={"min_league_matches": 10_000}).predict(match.id)
    assert out.probability_status == "NO_PROBABILITY"
    assert "禁止跨联赛" in out.probability_reason
