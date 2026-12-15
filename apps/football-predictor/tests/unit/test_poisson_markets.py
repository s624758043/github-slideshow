"""MD / matrix normalization / 1X2 tests."""

from __future__ import annotations

import ast
import math
from pathlib import Path

from app.domain.markets import one_x_two_from_matrix, score_probs, total_goals_probs
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.strength import (
    ATTACK_CONTRAST,
    MATCH_DECAY_HALF_LIFE,
    MatchSample,
    bayesian_smooth,
    build_prekick_index,
    build_venue_index,
    expected_goals,
)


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


def test_prekick_rates_use_both_venues_and_league_means() -> None:
    """Home-only window would drop the away games. League bases stay separate."""
    both = [MatchSample(0, 1, "home"), MatchSample(3, 0, "away")] * 30
    pre = build_prekick_index("t", "home", both, league_mu=1.5, poisson_k=5.0)
    home_only = build_venue_index("t", "home", both, league_mu=1.5, kappa=5.0)
    assert pre.sample_size == 60
    assert home_only.sample_size == 30
    assert pre.attack_index > home_only.attack_index

    level = [MatchSample(2, 1, "home"), MatchSample(1, 2, "away")] * 40
    home = build_prekick_index("h", "home", level, league_mu=1.5, poisson_k=5.0)
    away = build_prekick_index("a", "away", level, league_mu=1.5, poisson_k=5.0)
    lh, la = expected_goals(home, away, league_home=2.0, league_away=1.0)
    assert abs(lh - 2.0) < 0.03
    assert abs(la - 1.0) < 0.03

    short = build_prekick_index(
        "s", "home", [MatchSample(4, 0, "away")] * 2, league_mu=1.5, poisson_k=10.0
    )
    long = build_prekick_index(
        "s", "home", [MatchSample(4, 0, "away")] * 40, league_mu=1.5, poisson_k=10.0
    )
    assert short.sample_size == 2
    assert short.attack_index < long.attack_index


def test_attack_contrast_tilts_the_stronger_attack() -> None:
    strong = [MatchSample(3, 0, "home")] * 40
    weak = [MatchSample(0, 2, "home")] * 40
    home = build_prekick_index("h", "home", strong, league_mu=1.5, poisson_k=10.0)
    away = build_prekick_index("a", "away", weak, league_mu=1.5, poisson_k=10.0)
    assert home.attack_index > away.attack_index
    plain_h, plain_a = expected_goals(
        home, away, league_home=1.6, league_away=1.2, attack_contrast=0.0
    )
    tilted_h, tilted_a = expected_goals(home, away, league_home=1.6, league_away=1.2)
    factor = (home.attack_index / away.attack_index) ** ATTACK_CONTRAST
    assert ATTACK_CONTRAST == 0.093
    assert MATCH_DECAY_HALF_LIFE == 47.41
    assert tilted_h > plain_h
    assert tilted_a < plain_a
    assert abs(tilted_h - plain_h * factor) < 1e-12
    assert abs(tilted_a - plain_a / factor) < 1e-12


def test_match_count_decay_weights_the_latest_match() -> None:
    """Oldest first. Half-life 1 is weight 1, 1/2, 1/4 from the latest match back."""
    newest_hot = [
        MatchSample(0, 0, "home"),
        MatchSample(0, 0, "home"),
        MatchSample(5, 0, "home"),
    ]
    oldest_hot = [
        MatchSample(5, 0, "home"),
        MatchSample(0, 0, "home"),
        MatchSample(0, 0, "home"),
    ]
    hot_now = build_prekick_index(
        "t", "home", newest_hot, league_mu=1.5, poisson_k=10.0, match_half_life=1.0
    )
    hot_old = build_prekick_index(
        "t", "home", oldest_hot, league_mu=1.5, poisson_k=10.0, match_half_life=1.0
    )
    assert hot_now.sample_size == 3
    assert hot_now.attack_index > hot_old.attack_index

    seq = [
        MatchSample(1, 0, "home"),
        MatchSample(2, 1, "away"),
        MatchSample(3, 2, "home"),
    ]
    idx = build_prekick_index(
        "t", "home", seq, league_mu=1.5, poisson_k=10.0, match_half_life=1.0
    )
    # Weights 1/4, 1/2, 1 from oldest to newest. W=1.75, goals for 4.25, against 2.5.
    att = (4.25 / 1.5 + 10.0) / (1.75 + 10.0)
    deff = (2.5 / 1.5 + 10.0) / (1.75 + 10.0)
    assert abs(idx.attack_index - att) < 1e-12
    assert abs(idx.defense_index - deff) < 1e-12

    plain = build_prekick_index(
        "t", "home", seq, league_mu=1.5, poisson_k=10.0, match_half_life=math.inf
    )
    n, k, mu = 3.0, 10.0, 1.5
    raw_att = ((1 + 2 + 3) / n) / mu
    raw_def = ((0 + 1 + 2) / n) / mu
    assert abs(plain.attack_index - (n / (n + k)) * raw_att - k / (n + k)) < 1e-12
    assert abs(plain.defense_index - (n / (n + k)) * raw_def - k / (n + k)) < 1e-12

    produced = build_prekick_index("t", "home", seq, league_mu=1.5, poisson_k=10.0)
    explicit = build_prekick_index(
        "t",
        "home",
        seq,
        league_mu=1.5,
        poisson_k=10.0,
        match_half_life=MATCH_DECAY_HALF_LIFE,
    )
    assert produced.attack_index == explicit.attack_index
    assert produced.defense_index == explicit.defense_index
