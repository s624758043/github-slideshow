"""poisson-dc-0.4.4 day weights. The 47.41 match-count path stays in test_poisson_markets."""

from __future__ import annotations

import pytest

from app.domain.strength import (
    DAY_DECAY_HALF_LIFE,
    MATCH_DECAY_HALF_LIFE,
    MatchSample,
    build_prekick_index,
    build_weighted_prekick_index,
    canonical_season_name,
    day_decay_weight,
    estimate_league_priors,
    open_seasons,
)


def test_day_weight_is_two_to_the_minus_t_over_h() -> None:
    assert DAY_DECAY_HALF_LIFE == 270
    assert MATCH_DECAY_HALF_LIFE == 47.41
    assert day_decay_weight(270) == 0.5
    assert day_decay_weight(540) == 0.25
    assert day_decay_weight(180, 180) == 0.5
    with pytest.raises(ValueError):
        day_decay_weight(0)


def test_weight_outside_the_season_window_is_zero() -> None:
    starts = (
        ("2022-2023", "2022-08-01"),
        ("2023-2024", "2023-08-01"),
        ("2024-2025", "2024-08-01"),
        ("2025-2026", "2025-08-01"),
    )
    opened = open_seasons(starts, "2026-05-24", 3)
    assert opened == ("2023-2024", "2024-2025", "2025-2026")
    assert "2022-2023" not in opened
    # A 2026-05-24 Premier League match has not started 2026/27.
    epl = (
        ("2024-2025", "2025-01-01"),
        ("2025-2026", "2025-08-15"),
        ("2026/27", "2026-12-01"),
    )
    assert open_seasons(epl, "2026-05-24", 3) == ("2024-2025", "2025-2026")


def test_k_league_single_row_stays_in_2026() -> None:
    assert canonical_season_name("K League 1", "2026/27") == "2026"
    assert canonical_season_name("Premier League", "2026/27") == "2026/27"
    assert canonical_season_name("J1百年構想", "2026特別") == "2026特別"


def test_zero_weight_matches_omitting_the_match() -> None:
    kept = [MatchSample(1, 0, "home"), MatchSample(3, 1, "away")]
    with_zero = [MatchSample(9, 9, "home"), *kept]
    mu = 1.4
    full = build_weighted_prekick_index(
        "t", "home", with_zero, [0.0, 1.0, 1.0], league_mu=mu, poisson_k=10.0
    )
    dropped = build_weighted_prekick_index(
        "t", "home", kept, [1.0, 1.0], league_mu=mu, poisson_k=10.0
    )
    assert full.attack_index == dropped.attack_index
    assert full.defense_index == dropped.defense_index
    empty = build_weighted_prekick_index("t", "home", [], [], league_mu=mu, poisson_k=10.0)
    assert empty.attack_index == 1.0
    assert empty.defense_index == 1.0


def test_day_weight_shrinkage_matches_the_hand_formula() -> None:
    samples = [MatchSample(1, 0, "home", match_date="2026-05-01"), MatchSample(3, 1, "away")]
    weights = [day_decay_weight(10, 270), 1.0]
    mu = 1.5
    idx = build_weighted_prekick_index(
        "t", "home", samples, weights, league_mu=mu, poisson_k=10.0
    )
    scored = weights[0] * 1 + weights[1] * 3
    conceded = weights[0] * 0 + weights[1] * 1
    weight_sum = sum(weights)
    att = (scored / mu + 10.0) / (weight_sum + 10.0)
    deff = (conceded / mu + 10.0) / (weight_sum + 10.0)
    assert abs(idx.attack_index - att) < 1e-12
    assert abs(idx.defense_index - deff) < 1e-12
    # The match-count path is unchanged: default half-life still 47.41.
    produced = build_prekick_index("t", "home", samples, league_mu=mu, poisson_k=10.0)
    explicit = build_prekick_index(
        "t", "home", samples, league_mu=mu, poisson_k=10.0, match_half_life=MATCH_DECAY_HALF_LIFE
    )
    assert produced.attack_index == explicit.attack_index


def test_weighted_league_means_and_empty_fallback() -> None:
    priors = estimate_league_priors([(2, 0), (0, 0)], [1.0, 1.0])
    assert priors.home_gpg == 1.0
    assert priors.away_gpg == 0.0
    dropped = estimate_league_priors([(2, 0), (0, 4)], [1.0, 0.0])
    assert dropped.home_gpg == 2.0
    assert dropped.away_gpg == 0.0
    empty = estimate_league_priors([(2, 0)], [0.0])
    assert empty.home_gpg == 1.3
    assert empty.away_gpg == 1.3
    assert estimate_league_priors([]).mu == 1.3
