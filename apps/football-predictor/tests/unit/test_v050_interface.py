"""Golden lock and the pure predict/evaluate boundary."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.application.predict import DEFAULT_MODEL_VERSION, DEFAULT_PARAMS
from app.domain.probability_api import (
    PRODUCTION_VERSION,
    ActualResult,
    Experiment,
    HistoricalMatch,
    MatchSpec,
    evaluate,
    predict,
    structural_elo_probs,
)
from app.domain.strength import ATTACK_CONTRAST, DAY_DECAY_HALF_LIFE

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_v050_golden.py"
GOLDEN = ROOT / "tests" / "fixtures" / "v050_golden_output.json"


def _loader():
    spec = importlib.util.spec_from_file_location("build_v050_golden", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _close(got, expected, path=""):
    if isinstance(expected, float):
        assert isinstance(got, float), path
        assert got == pytest.approx(expected, abs=1e-9, rel=0), path
        return
    if isinstance(expected, dict):
        assert set(got) == set(expected), path
        for key in expected:
            _close(got[key], expected[key], f"{path}.{key}")
        return
    if isinstance(expected, list):
        assert len(got) == len(expected), path
        for i, (left, right) in enumerate(zip(got, expected)):
            _close(left, right, f"{path}[{i}]")
        return
    assert got == expected, path


def test_golden_matches_default_predict() -> None:
    module = _loader()
    match, rows = module.build_case()
    got = predict(match, rows).as_dict()
    locked = json.loads(GOLDEN.read_text(encoding="utf-8"))
    _close(got, locked["predict"])
    assert got["path"] == "default"
    assert got["experiment_id"] is None
    assert got["model_version"] == "poisson-dc-0.4.4"
    assert got["elo_1x2"] is None
    assert locked["adjunct_not_from_service"]["elo"]["probs"] is not None
    assert got["elo_1x2"] != locked["adjunct_not_from_service"]["elo"]["probs"]


def test_default_constants_stay_on_044() -> None:
    assert DEFAULT_MODEL_VERSION == PRODUCTION_VERSION == "poisson-dc-0.4.4"
    assert DEFAULT_PARAMS["rho"] == -0.05
    assert DEFAULT_PARAMS["poisson_k"] == 10.0
    assert DEFAULT_PARAMS["temperature_1x2"] == 1.0
    assert DEFAULT_PARAMS["attack_contrast"] == ATTACK_CONTRAST == 0.093
    assert DAY_DECAY_HALF_LIFE == 270.0


def test_sources_do_not_pretend_service_emits_elo_or_poisson_1x2() -> None:
    module = _loader()
    bundle = predict(*module.build_case())
    assert "PredictMatch.one_x_two" in bundle.sources["dixon_coles_1x2"]
    assert "does not emit" in bundle.sources["poisson_1x2"]
    assert "does not compute Elo" in bundle.sources["elo_1x2"]
    assert bundle.elo_1x2 is None
    assert bundle.poisson_1x2 is not None
    assert bundle.dixon_coles_1x2 is not None


def test_poisson_and_dc_are_not_averaged() -> None:
    module = _loader()
    bundle = predict(*module.build_case())
    average = {
        key: (bundle.poisson_1x2[key] + bundle.dixon_coles_1x2[key]) / 2 for key in "HDA"
    }
    assert average != bundle.poisson_1x2
    assert average != bundle.dixon_coles_1x2
    assert abs(sum(bundle.poisson_1x2.values()) - 1.0) < 1e-12
    assert abs(sum(bundle.dixon_coles_1x2.values()) - 1.0) < 1e-12
    assert all(value >= 0.0 for value in bundle.poisson_1x2.values())
    assert all(value >= 0.0 for row in bundle.dixon_coles_matrix for value in row)


def test_tail_does_not_decide_1x2_and_proxy_differs() -> None:
    module = _loader()
    bundle = predict(*module.build_case())
    assert bundle.tail is not None and bundle.tail > 0.0
    assert bundle.handicap_service != bundle.handicap_full_grid
    grid_sum = sum(sum(row) for row in bundle.dixon_coles_matrix)
    assert abs(grid_sum - 1.0) < 1e-9
    shown = 0.0
    for x in range(9):
        for y in range(9):
            shown += bundle.dixon_coles_matrix[x][y]
    assert bundle.tail == pytest.approx(1.0 - shown, abs=1e-9)


def test_same_day_and_other_league_stay_out_of_default() -> None:
    module = _loader()
    match, rows = module.build_case()
    bundle = predict(match, rows)
    used = {item["match_id"] for item in bundle.history_used}
    assert "same-day" not in used
    assert "other-league" not in used
    assert "other-country-same-id" in used
    without = [row for row in rows if row.match_id != "other-country-same-id"]
    other = predict(match, without)
    assert other.lambda_home != bundle.lambda_home


def test_strict_same_day_weight_one_does_not_change_default() -> None:
    module = _loader()
    match, rows = module.build_case()
    default = predict(match, rows)
    strict = predict(match, rows, Experiment(experiment_id="strict-clock", strict_completed=True))
    assert default.path == "default"
    assert strict.path == "experiment"
    assert strict.experiment_id == "strict-clock"
    assert "strict_completed" in strict.flags
    same = next(item for item in strict.history_used if item["match_id"] == "same-day")
    assert same["same_day_weight"] == 1.0
    assert same["weight_reason"] == "same_day_completed_before_kickoff"
    assert strict.lambda_home != default.lambda_home
    again = predict(match, rows)
    assert again.lambda_home == default.lambda_home


def test_strict_missing_clock_excludes_same_day() -> None:
    module = _loader()
    match, rows = module.build_case()
    blind = []
    for row in rows:
        if row.match_id == "same-day":
            blind.append(
                HistoricalMatch(
                    match_id=row.match_id,
                    match_date=row.match_date,
                    league_id=row.league_id,
                    league=row.league,
                    season=row.season,
                    home_team=row.home_team,
                    away_team=row.away_team,
                    ft_home=row.ft_home,
                    ft_away=row.ft_away,
                    country=row.country,
                    completed_at=None,
                )
            )
        else:
            blind.append(row)
    strict = predict(match, blind, Experiment(experiment_id="no-clock", strict_completed=True))
    assert "same-day" not in {item["match_id"] for item in strict.history_used}


def test_kickoff_clock_is_not_a_completion_time() -> None:
    module = _loader()
    match, rows = module.build_case()
    forged = []
    for row in rows:
        if row.match_id != "same-day":
            forged.append(row)
            continue
        forged.append(
            HistoricalMatch(
                match_id=row.match_id,
                match_date=row.match_date,
                league_id=row.league_id,
                league=row.league,
                season=row.season,
                home_team=row.home_team,
                away_team=row.away_team,
                ft_home=row.ft_home,
                ft_away=row.ft_away,
                kickoff_at="2024-09-20T12:00:00+00:00",
                completed_at=None,
            )
        )
    out = predict(match, forged, Experiment(experiment_id="kickoff-only", strict_completed=True))
    assert "same-day" not in {item["match_id"] for item in out.history_used}
    assert out.parameter_snapshot["completed_at_from_kickoff"] is False
    assert out.parameter_snapshot["replay_mode"] == "strict_completed"
    assert predict(match, rows).parameter_snapshot["replay_mode"] == "match_date"


def test_kickoff_plus_regulation_is_not_completion() -> None:
    module = _loader()
    match, rows = module.build_case()
    for completed_at in (
        "2024-09-20T12:00:00+00:00",
        "2024-09-20T13:30:00+00:00",
        "2024-09-20T14:00:00+00:00",
    ):
        forged = []
        for row in rows:
            if row.match_id != "same-day":
                forged.append(row)
                continue
            forged.append(
                HistoricalMatch(
                    match_id=row.match_id,
                    match_date=row.match_date,
                    league_id=row.league_id,
                    league=row.league,
                    season=row.season,
                    home_team=row.home_team,
                    away_team=row.away_team,
                    ft_home=row.ft_home,
                    ft_away=row.ft_away,
                    kickoff_at="2024-09-20T12:00:00+00:00",
                    completed_at=completed_at,
                )
            )
        out = predict(match, forged, Experiment(experiment_id="proxy-clock", strict_completed=True))
        assert "same-day" not in {item["match_id"] for item in out.history_used}


def test_naive_timestamps_are_excluded() -> None:
    module = _loader()
    match, rows = module.build_case()
    naive_match = MatchSpec(
        match_id=match.match_id,
        match_date=match.match_date,
        kickoff_at="2024-09-20T18:00:00",
        league_id=match.league_id,
        league=match.league,
        country=match.country,
        season=match.season,
        home_team=match.home_team,
        away_team=match.away_team,
        handicap_line=match.handicap_line,
    )
    forged = []
    for row in rows:
        if row.match_id != "same-day":
            forged.append(row)
            continue
        forged.append(
            HistoricalMatch(
                match_id=row.match_id,
                match_date=row.match_date,
                league_id=row.league_id,
                league=row.league,
                season=row.season,
                home_team=row.home_team,
                away_team=row.away_team,
                ft_home=row.ft_home,
                ft_away=row.ft_away,
                kickoff_at="2024-09-20T12:00:00",
                completed_at="2024-09-20T14:30:00",
            )
        )
    out = predict(naive_match, forged, Experiment(experiment_id="naive-clock", strict_completed=True))
    assert "same-day" not in {item["match_id"] for item in out.history_used}


def test_strict_rejects_timezone_mismatch() -> None:
    module = _loader()
    match, rows = module.build_case()
    mixed = []
    for row in rows:
        if row.match_id != "same-day":
            mixed.append(row)
            continue
        mixed.append(
            HistoricalMatch(
                match_id=row.match_id,
                match_date=row.match_date,
                league_id=row.league_id,
                league=row.league,
                season=row.season,
                home_team=row.home_team,
                away_team=row.away_team,
                ft_home=row.ft_home,
                ft_away=row.ft_away,
                completed_at="2024-09-20T14:00:00",
                kickoff_at=row.kickoff_at,
            )
        )
    # Fixture kickoff is offset-aware; completed_at here is naive.
    out = predict(match, mixed, Experiment(experiment_id="tz", strict_completed=True))
    assert "same-day" not in {item["match_id"] for item in out.history_used}


def test_predict_rejects_odds_results_and_production_experiment_id() -> None:
    module = _loader()
    match, rows = module.build_case()
    with pytest.raises(TypeError):
        predict({"match_id": "x", "odds": 1.5}, rows)
    with pytest.raises(ValueError):
        predict(match, rows, Experiment(experiment_id="poisson-dc-0.4.4"))
    with pytest.raises(TypeError):
        predict(match, rows, odds=1.8)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        evaluate(predict(match, rows), {"ft_home": 1, "ft_away": 0})  # type: ignore[arg-type]


def test_evaluate_is_separate_and_has_no_stake() -> None:
    module = _loader()
    bundle = predict(*module.build_case())
    scored = evaluate(bundle, ActualResult(ft_home=1, ft_away=0))
    assert scored["result"] == "H"
    assert scored["log_loss_dixon_coles"] is not None
    assert scored["log_loss_poisson"] is not None
    assert scored["log_loss_elo"] is None
    assert "stake" not in scored
    assert bundle.elo_1x2 is None


def test_structural_elo_matches_store_module_when_present() -> None:
    store = Path(
        "/cursor/stores/bc-3dc8f946-d45c-4e51-b014-41b848a980e7/"
        "football-backtest-2025-2026/models/elo_model.py"
    )
    if not store.is_file():
        pytest.skip("elo_model.py is not on this machine")
    spec = importlib.util.spec_from_file_location("elo_model_ref", store)
    elo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(elo)
    params = elo.structural_parameters([{"result": "D"} for _ in range(40)])
    ref = elo.raw_probs(1510.0, 1490.0, params["home_advantage"], params["scale"], 0.25, params["draw_slope"])
    got = structural_elo_probs(1510.0, 1490.0, home_points=60.0, draw_base=0.25, draw_slope=0.8)
    assert got["H"] == pytest.approx(ref[0], abs=1e-12)
    assert got["D"] == pytest.approx(ref[1], abs=1e-12)
    assert got["A"] == pytest.approx(ref[2], abs=1e-12)
    assert params["k"] == 20
    assert params["home_advantage"] == 60
