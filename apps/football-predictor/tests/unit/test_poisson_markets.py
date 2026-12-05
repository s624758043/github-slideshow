"""MD / matrix normalization / 1X2 tests."""

from __future__ import annotations

import ast
from pathlib import Path

from app.domain.markets import one_x_two_from_matrix, score_probs, total_goals_probs
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.strength import MatchSample, bayesian_smooth, build_venue_index


def test_md03_one_x_two_sums_to_one() -> None:
    matrix = build_dixon_coles_matrix(1.35, 1.05, rho=-0.08)
    ox = one_x_two_from_matrix(matrix)
    assert abs(ox.sum() - 1.0) < 1e-9


def test_matrix_grid_plus_tail_sums_to_one() -> None:
    matrix = build_dixon_coles_matrix(1.8, 1.2, rho=-0.05)
    assert abs(matrix.total_probability() - 1.0) < 1e-9
    scores = score_probs(matrix)
    assert abs(sum(scores.values()) - 1.0) < 1e-9
    totals = total_goals_probs(matrix)
    assert abs(sum(totals.values()) - 1.0) < 1e-9


def test_md01_output_has_lambda_and_matrix() -> None:
    matrix = build_dixon_coles_matrix(1.1, 0.9)
    assert matrix.lambda_home == 1.1
    assert matrix.grid.shape == (9, 9)
    assert matrix.tail_prob >= 0


def test_md02_no_subjective_score_path_in_domain() -> None:
    domain_root = Path(__file__).resolve().parents[2] / "backend" / "app" / "domain"
    for path in domain_root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name != "subjective_score_to_prob"
            if isinstance(node, ast.Name):
                assert node.id != "subjective_score_to_prob"


def test_md04_sample_size_and_smoothing() -> None:
    samples = [
        MatchSample(2, 0, "home"),
        MatchSample(1, 1, "home"),
        MatchSample(3, 1, "home"),
    ]
    smoothed = build_venue_index("t", "home", samples, league_mu=1.3, kappa=5.0, apply_smoothing=True)
    raw = build_venue_index("t", "home", samples, league_mu=1.3, kappa=5.0, apply_smoothing=False)
    assert smoothed.sample_size == 3
    assert raw.sample_size == 3
    assert smoothed.attack_index != raw.attack_index or smoothed.defense_index != raw.defense_index
    assert abs(bayesian_smooth(2.0, 0, 1.0, 5.0) - 1.0) < 1e-12
