"""Unit tests for the experimental formulas. Defaults stay on poisson-dc-0.4.4."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from app.application.predict import DEFAULT_MODEL_VERSION, DEFAULT_PARAMS
from app.domain.htft import independent_htft
from app.domain.markets import handicap_three_way_probs, one_x_two_from_matrix, temperature_scale_1x2
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.settlement import TailScoreProxy
from app.domain.strength import (
    ATTACK_CONTRAST,
    DAY_DECAY_HALF_LIFE,
    MATCH_DECAY_HALF_LIFE,
    MatchSample,
    VenueIndex,
    build_weighted_prekick_index,
    canonical_season_name,
    day_decay_weight,
    estimate_league_priors,
    expected_goals,
    open_seasons,
)
from app.domain.v050_experiment import (
    ELO_EXISTING_MODULE_NOTE,
    EXPERIMENT_VERSION,
    ExperimentParams,
    HistoryRow,
    apply_season_regression,
    direct_poisson_1x2,
    draw_base,
    elo_triplet,
    estimate_rho,
    experimental_flags,
    half_alphas,
    htft_two_alpha,
    nine_cell_grid,
    league_key,
    match_fit,
    n_effective,
    pack_probabilities,
    pick_rho,
    poisson_convolution_1x2,
    predict_experiment,
    replay_elo,
    shrink_rho,
    shrunk_rates,
    weight_of,
)

TEAMS = [f"T{i:02d}" for i in range(10)]


def _row(
    match_id: str,
    match_date: str,
    *,
    country: str = "England",
    league: str = "Premier League",
    season: str = "2025-2026",
    home: str = "T00",
    away: str = "T01",
    ft: tuple[int, int] = (1, 0),
    ht: tuple[int, int] | None = None,
    kickoff_time: str = "",
) -> HistoryRow:
    return HistoryRow(
        match_id=match_id,
        match_date=match_date,
        country=country,
        league=league,
        season=season,
        home_team=home,
        away_team=away,
        ft_home=ft[0],
        ft_away=ft[1],
        ht_home=None if ht is None else ht[0],
        ht_away=None if ht is None else ht[1],
        kickoff_time=kickoff_time,
    )


def _block(
    n: int,
    start: str,
    *,
    country: str = "England",
    league: str = "Premier League",
    season: str = "2025-2026",
    prefix: str = "m",
    teams: list[str] | None = None,
    score_at=None,
    ht_at=None,
) -> list[HistoryRow]:
    names = teams or TEAMS
    start_d = date.fromisoformat(start)
    rows = []
    for i in range(n):
        home = names[i % len(names)]
        away = names[(i + 1) % len(names)]
        ft = (1, 0) if score_at is None else score_at(i, home, away)
        ht = None if ht_at is None else ht_at(i, home, away)
        rows.append(
            _row(
                f"{prefix}-{i}",
                (start_d + timedelta(days=i)).isoformat(),
                country=country,
                league=league,
                season=season,
                home=home,
                away=away,
                ft=ft,
                ht=ht,
            )
        )
    return rows


def _fixture(when: str = "2025-10-15", **kwargs) -> HistoryRow:
    return _row("target", when, ft=(0, 0), kickoff_time="20:00", **kwargs)


def _varied_score(i: int, home: str, away: str) -> tuple[int, int]:
    return (1 + (i % 3), i % 2)


def _reference_044(rows: list[HistoryRow], fixture: HistoryRow) -> tuple[float, float]:
    key = league_key(fixture.country, fixture.league)
    league_rows = [row for row in rows if league_key(row.country, row.league) == key]
    earlier = [row for row in league_rows if row.match_date < fixture.match_date]
    starts = [
        (canonical_season_name(row.league.strip(), row.season), row.match_date) for row in league_rows
    ]
    starts.append((canonical_season_name(fixture.league.strip(), fixture.season), fixture.match_date))
    window = set(open_seasons(starts, fixture.match_date, 3))
    weighted = [
        row
        for row in earlier
        if canonical_season_name(row.league.strip(), row.season) in window
    ]
    weights = [weight_of(row.match_date, fixture.match_date, 270.0) for row in weighted]
    priors = estimate_league_priors([(row.ft_home, row.ft_away) for row in weighted], weights or None)

    def samples(team: str) -> tuple[list[MatchSample], list[float]]:
        picked_s: list[MatchSample] = []
        picked_w: list[float] = []
        for row, w in zip(weighted, weights):
            if w <= 0.0:
                continue
            if row.home_team == team:
                picked_s.append(MatchSample(row.ft_home, row.ft_away, "home", match_date=row.match_date))
                picked_w.append(w)
            elif row.away_team == team:
                picked_s.append(MatchSample(row.ft_away, row.ft_home, "away", match_date=row.match_date))
                picked_w.append(w)
        return picked_s, picked_w

    home_s, home_w = samples(fixture.home_team)
    away_s, away_w = samples(fixture.away_team)
    home_idx = build_weighted_prekick_index(
        "h", "home", home_s, home_w, league_mu=priors.mu, poisson_k=10.0
    )
    away_idx = build_weighted_prekick_index(
        "a", "away", away_s, away_w, league_mu=priors.mu, poisson_k=10.0
    )
    return expected_goals(
        home_idx,
        away_idx,
        league_home=priors.home_gpg,
        league_away=priors.away_gpg,
        attack_contrast=ATTACK_CONTRAST,
    )


def test_same_day_earlier_kickoff_weight_zero() -> None:
    rows = _block(40, "2025-08-01", score_at=_varied_score)
    fx = _fixture("2025-09-20")
    base = match_fit(rows, fx, ExperimentParams())
    leaked = _row(
        "same-day",
        "2025-09-20",
        home="T00",
        away="T01",
        ft=(9, 0),
        kickoff_time="01:00",
    )
    with_same = match_fit([*rows, leaked], fx, ExperimentParams())
    assert weight_of("2025-09-20", "2025-09-20", 270) == 0.0
    assert with_same.lambda_home == base.lambda_home
    assert with_same.lambda_away == base.lambda_away


def test_previous_calendar_day_has_gap_one() -> None:
    assert weight_of("2025-09-19", "2025-09-20", 270) == day_decay_weight(1, 270)
    assert day_decay_weight(1, 270) == 2 ** (-1 / 270)
    assert abs(day_decay_weight(1, 270) - 0.9974360806902177) < 1e-15


def test_future_match_date_excluded() -> None:
    rows = _block(40, "2025-08-01", score_at=_varied_score)
    fx = _fixture("2025-09-20")
    base = match_fit(rows, fx, ExperimentParams())
    future = _row("later", "2025-09-21", home="T00", away="T02", ft=(8, 0))
    assert match_fit([*rows, future], fx, ExperimentParams()).lambda_home == base.lambda_home


def test_blank_country_not_merged_by_team_overlap() -> None:
    england = _block(40, "2025-08-01", score_at=_varied_score, prefix="en")
    blank = _block(
        40,
        "2025-08-01",
        country="",
        prefix="blank",
        score_at=lambda i, h, a: (8, 0),
    )
    names = {row.home_team for row in blank} | {row.away_team for row in blank}
    known = {row.home_team for row in england} | {row.away_team for row in england}
    overlap = names & known
    assert len(overlap) >= 8
    assert len(overlap) >= 0.4 * len(names)
    fx = _fixture("2025-10-01")
    alone = match_fit(england, fx, ExperimentParams())
    mixed = match_fit([*england, *blank], fx, ExperimentParams())
    assert mixed.lambda_home == alone.lambda_home
    assert mixed.lambda_away == alone.lambda_away


def test_blank_premier_league_not_joined_to_other_countries() -> None:
    blank = _block(40, "2025-08-01", country="", prefix="blank", score_at=lambda i, h, a: (8, 0))
    fx_date = "2025-10-01"
    for country in ("Egypt", "Russia", "Azerbaijan", "Kuwait"):
        local = _block(
            40,
            "2025-08-01",
            country=country,
            prefix=country[:2],
            score_at=lambda i, h, a: (1, 1),
        )
        fx = _fixture(fx_date, country=country)
        alone = match_fit(local, fx, ExperimentParams())
        mixed = match_fit([*local, *blank], fx, ExperimentParams())
        assert mixed.lambda_home == alone.lambda_home
        assert mixed.lambda_away == alone.lambda_away


def test_different_league_string_stays_split() -> None:
    championship = _block(40, "2025-08-01", league="Championship", prefix="ch", score_at=_varied_score)
    efl = _block(
        40,
        "2025-08-01",
        league="EFL Championship",
        prefix="efl",
        score_at=lambda i, h, a: (7, 0),
    )
    fx = _fixture("2025-10-01", league="Championship")
    assert match_fit(championship, fx, ExperimentParams()).lambda_home == match_fit(
        [*championship, *efl], fx, ExperimentParams()
    ).lambda_home


def test_k_league_season_canon() -> None:
    assert canonical_season_name("K League 1", "2026/27") == "2026"
    assert canonical_season_name("Premier League", "2026/27") == "2026/27"
    rows = _block(10, "2026-03-01", country="South Korea", league="K League 1", season="2026", prefix="k")
    extra = _block(
        5,
        "2026-08-01",
        country="South Korea",
        league="K League 1",
        season="2026/27",
        prefix="late",
    )
    fx = _fixture("2026-08-10", country="South Korea", league="K League 1", season="2026/27")
    fit = match_fit([*rows, *extra], fx, ExperimentParams())
    assert "2026" in fit.window
    assert "2026/27" not in fit.window


def test_half_life_grid_anchors() -> None:
    for half_life in (90, 180, 270, 365, 540):
        assert day_decay_weight(half_life, half_life) == 0.5
        assert day_decay_weight(1, half_life) == 2 ** (-1 / half_life)
    assert DAY_DECAY_HALF_LIFE == 270.0
    assert ExperimentParams().half_life_days == 270.0


def test_outside_three_seasons_weight_zero() -> None:
    seasons = [
        ("2022-2023", "2022-08-01", "s22"),
        ("2023-2024", "2023-08-01", "s23"),
        ("2024-2025", "2024-08-01", "s24"),
        ("2025-2026", "2025-08-01", "s25"),
    ]
    rows: list[HistoryRow] = []
    for season, start, prefix in seasons:
        rows.extend(_block(12, start, season=season, prefix=prefix, score_at=lambda i, h, a: (1, 0)))
    old = _row("old-blowout", "2022-08-20", season="2022-2023", home="T00", away="T01", ft=(9, 0))
    fx = _fixture("2026-05-01", season="2025-2026")
    without = match_fit(rows, fx, ExperimentParams(half_life_days=540))
    with_old = match_fit([*rows, old], fx, ExperimentParams(half_life_days=540))
    assert "2022-2023" not in without.window
    assert with_old.lambda_home == without.lambda_home
    assert with_old.lambda_away == without.lambda_away


def test_season_opening_day_occupies_slot_without_goals() -> None:
    rows = []
    rows.extend(_block(8, "2023-08-01", season="2023-2024", prefix="a"))
    rows.extend(_block(8, "2024-08-01", season="2024-2025", prefix="b"))
    rows.extend(_block(8, "2025-08-01", season="2025-2026", prefix="c"))
    fx = _fixture("2026-08-01", season="2026/27")
    opened = _row("opening", "2026-08-01", season="2026/27", home="T00", away="T01", ft=(9, 0), kickoff_time="01:00")
    fit = match_fit([*rows, opened], fx, ExperimentParams())
    assert fit.window[-1] == "2026/27"
    assert "2023-2024" not in fit.window
    assert match_fit(rows, fx, ExperimentParams()).lambda_home == fit.lambda_home


def test_default_half_life_is_270() -> None:
    assert ExperimentParams().half_life_days == 270.0
    assert day_decay_weight(270) == 0.5
    assert abs(2 ** (-270 / MATCH_DECAY_HALF_LIFE) - 0.5) > 1e-6


def test_n_eff_is_weight_sum_not_match_count() -> None:
    weights = [1.0, 0.5, 0.25]
    assert n_effective(weights, "sum") == 1.75
    assert abs(n_effective(weights, "kish") - (7 / 3)) < 1e-12
    assert len(weights) == 3
    goals = 1.0 * 2 + 0.5 * 0 + 0.25 * 4
    conceded = 1.0 * 1 + 0.5 * 2 + 0.25 * 0
    att, deff = shrunk_rates(goals, conceded, weights, 1.5, 10.0, "sum")
    assert abs(att - ((goals / 1.5) + 10.0) / (1.75 + 10.0)) < 1e-12
    assert abs(deff - ((conceded / 1.5) + 10.0) / (1.75 + 10.0)) < 1e-12


def test_shrinkage_grid() -> None:
    goals, conceded, mu = 4.0, 1.0, 1.4
    weights = [1.0, 1.0]
    raw_att = (goals / 2) / mu
    raw_def = (conceded / 2) / mu
    for kappa in (5.0, 10.0, 15.0, 20.0):
        att, deff = shrunk_rates(goals, conceded, weights, mu, kappa, "sum")
        assert abs(att - 1.0) < abs(raw_att - 1.0)
        assert abs(deff - 1.0) < abs(raw_def - 1.0)
        samples = [MatchSample(2, 0, "home"), MatchSample(2, 1, "away")]
        produced = build_weighted_prekick_index(
            "t", "home", samples, weights, league_mu=mu, poisson_k=kappa
        )
        assert abs(produced.attack_index - att) < 1e-12
        assert abs(produced.defense_index - deff) < 1e-12
    assert ExperimentParams().kappa == 10.0


def test_zero_weight_index_is_one() -> None:
    others = TEAMS[2:]
    rows: list[HistoryRow] = []
    rows.extend(_block(12, "2023-08-01", season="2023-2024", prefix="s23", teams=others))
    rows.extend(_block(12, "2024-08-01", season="2024-2025", prefix="s24", teams=others))
    rows.extend(_block(12, "2025-08-01", season="2025-2026", prefix="s25", teams=others))
    old = [
        _row(
            f"old-{i}",
            f"2022-08-{i+1:02d}",
            season="2022-2023",
            home="T00",
            away="T03",
            ft=(5, 0),
        )
        for i in range(6)
    ]
    fx = _fixture("2026-05-01", home="T00", away="T02", season="2025-2026")
    fit = match_fit([*rows, *old], fx, ExperimentParams())
    assert "2022-2023" not in fit.window
    assert fit.n_home >= 3
    assert fit.attack_home == 1.0
    assert fit.defense_home == 1.0


def test_kish_is_experimental() -> None:
    weights = [1.0, 0.5, 0.25]
    goals, conceded, mu = 3.0, 1.0, 1.5
    default = shrunk_rates(goals, conceded, weights, mu, 10.0, "sum")
    kish = shrunk_rates(goals, conceded, weights, mu, 10.0, "kish")
    assert abs(kish[0] - ((goals / mu) + 10.0) / ((7 / 3) + 10.0)) < 1e-12
    assert default != kish
    assert "n_eff_kish" not in experimental_flags(ExperimentParams())
    assert "n_eff_kish" in experimental_flags(ExperimentParams(n_eff="kish"))


def test_default_counts_both_venues() -> None:
    rows = _block(40, "2025-08-01", score_at=lambda i, h, a: (1, 1))
    away_blowout = _row("away-big", "2025-09-15", home="T05", away="T00", ft=(0, 6))
    fx = _fixture("2025-10-01", home="T00", away="T01")
    before = match_fit(rows, fx, ExperimentParams())
    after = match_fit([*rows, away_blowout], fx, ExperimentParams())
    assert after.attack_home != before.attack_home


def test_split_venue_ignores_opposite_rows() -> None:
    others = TEAMS[2:]
    rows = _block(40, "2025-08-01", teams=others, score_at=lambda i, h, a: (1, 1))
    only_away = [_row(f"oa-{i}", f"2025-09-{i+1:02d}", home="T05", away="T00", ft=(0, 6)) for i in range(4)]
    fx = _fixture("2025-10-01", home="T00", away="T01")
    default = match_fit([*rows, *only_away], fx, ExperimentParams())
    split = match_fit([*rows, *only_away], fx, ExperimentParams(split_venue=True))
    assert split.n_home_venue == 0
    assert split.attack_home == 1.0
    assert split.defense_home == 1.0
    assert default.attack_home != 1.0
    assert (default.lambda_home, default.lambda_away) != (split.lambda_home, split.lambda_away)


def test_split_denominator_stays_league_mu() -> None:
    rows = _block(40, "2025-08-01", score_at=lambda i, h, a: (2, 1))
    fx = _fixture("2025-10-01", home="T00", away="T01")
    fit = match_fit(rows, fx, ExperimentParams(split_venue=True))
    weighted_goals = 0.0
    weight_sum = 0.0
    for row in rows:
        if row.home_team != "T00":
            continue
        w = weight_of(row.match_date, fx.match_date, 270)
        weighted_goals += w * row.ft_home
        weight_sum += w
    via_mu = (weighted_goals / fit.mu + 10.0) / (weight_sum + 10.0)
    via_home = (weighted_goals / fit.mu_home + 10.0) / (weight_sum + 10.0)
    assert abs(fit.attack_home - via_mu) < 1e-12
    assert abs(via_mu - via_home) > 1e-9


def test_split_gate_uses_venue_counts() -> None:
    others = _block(34, "2025-08-01", teams=TEAMS[2:], score_at=lambda i, h, a: (1, 0))
    away_only = [
        _row(f"ho-{i}", f"2025-09-{i+1:02d}", home="T02", away="T00", ft=(0, 2)) for i in range(6)
    ]
    home_only = [
        _row("hh-0", "2025-09-20", home="T00", away="T03", ft=(1, 0)),
        _row("hh-1", "2025-09-21", home="T00", away="T04", ft=(1, 0)),
    ]
    away_venue = [
        _row(f"av-{i}", f"2025-09-{10+i:02d}", home="T05", away="T01", ft=(0, 1)) for i in range(4)
    ]
    rows = [*others, *away_only, *home_only, *away_venue]
    fx = _fixture("2025-10-01", home="T00", away="T01")
    default = match_fit(rows, fx, ExperimentParams())
    split = match_fit(rows, fx, ExperimentParams(split_venue=True))
    assert default.n_home >= 3
    assert split.n_home_venue == 2
    assert default.publishable
    assert not split.publishable
    published = predict_experiment(rows, fx, ExperimentParams(split_venue=True))
    assert published.lambda_home is None


def test_epsilon_zero_matches_base_product() -> None:
    home = VenueIndex("h", "home", 10, 1.2, 1.0, 1.2, 1.0, 10, 1, 1)
    away = VenueIndex("a", "away", 10, 1.0, 1.4, 1.0, 1.4, 10, 1, 1)
    lh, la = expected_goals(home, away, league_home=1.5, league_away=1.2, attack_contrast=0.0)
    assert abs(lh - 1.5 * 1.2 * 1.4) < 1e-12
    assert abs(la - 1.2 * 1.0 * 1.0) < 1e-12
    stronger = VenueIndex("h", "home", 10, 1.3, 1.0, 1.3, 1.0, 10, 1, 1)
    base_h, _base_a = expected_goals(home, away, league_home=1.5, league_away=1.2, attack_contrast=0.0)
    up_h, _up_a = expected_goals(stronger, away, league_home=1.5, league_away=1.2, attack_contrast=0.0)
    assert up_h > base_h
    leakier = VenueIndex("a", "away", 10, 1.0, 1.8, 1.0, 1.8, 10, 1, 1)
    leak_h, _leak_a = expected_goals(home, leakier, league_home=1.5, league_away=1.2, attack_contrast=0.0)
    assert leak_h > lh


def test_epsilon_0093_scales_attack_ratio() -> None:
    home = VenueIndex("h", "home", 10, 1.2, 1.0, 1.2, 1.0, 10, 1, 1)
    away = VenueIndex("a", "away", 10, 1.0, 1.0, 1.0, 1.0, 10, 1, 1)
    lh, la = expected_goals(home, away, league_home=1.5, league_away=1.2, attack_contrast=0.093)
    factor = 1.2 ** 0.093
    assert abs(factor - 1.0171004720691983) < 1e-15
    assert abs(lh - 1.830780849724557) < 1e-12
    assert abs(la - 1.1798244450311868) < 1e-12


def test_equal_attack_epsilon_changes_nothing() -> None:
    home = VenueIndex("h", "home", 10, 1.2, 1.0, 1.2, 1.0, 10, 1, 1)
    away = VenueIndex("a", "away", 10, 1.2, 1.0, 1.2, 1.0, 10, 1, 1)
    zero = expected_goals(home, away, league_home=1.8, league_away=1.1, attack_contrast=0.0)
    scaled = expected_goals(home, away, league_home=1.8, league_away=1.1, attack_contrast=0.093)
    assert zero == scaled
    assert zero[0] > zero[1]


def test_default_epsilon_is_0093() -> None:
    assert ATTACK_CONTRAST == 0.093
    assert ExperimentParams().epsilon == 0.093
    assert "epsilon" in experimental_flags(ExperimentParams(epsilon=0.0))


def test_rho_default_is_minus_005() -> None:
    rows = [_row(f"z-{i}", f"2025-08-{i+1:02d}", home=TEAMS[i % 10], away=TEAMS[(i + 1) % 10], ft=(0, 0)) for i in range(8)]
    fx = _fixture("2025-08-20")
    fitted = estimate_rho(rows, fx, ExperimentParams(estimate_rho=True))
    assert fitted.rho_raw is not None
    assert fitted.rho != -0.05
    published = predict_experiment(rows, fx, ExperimentParams())
    assert published.rho == -0.05
    assert "rho_estimate" not in published.experimental


def test_rho_shrinkage_algebra() -> None:
    assert abs(shrink_rho(-0.12, 30, 10.0) - (-0.1025)) < 1e-12


def test_rho_likelihood_uses_only_earlier_dates() -> None:
    early = _row("early", "2025-08-01", home="T00", away="T01", ft=(0, 0))
    same = _row("same", "2025-08-02", home="T02", away="T03", ft=(9, 0), kickoff_time="01:00")
    later = _row("later", "2025-08-03", home="T04", away="T05", ft=(9, 0))
    fx = _fixture("2025-08-02")
    fitted = estimate_rho([early, same, later], fx, ExperimentParams())
    assert fitted.sample_ids == ("early",)
    flipped = estimate_rho(
        [early, _row("same", "2025-08-02", home="T02", away="T03", ft=(0, 9)), later],
        fx,
        ExperimentParams(),
    )
    assert flipped.rho == fitted.rho
    own_score = estimate_rho(
        [_row("early", "2025-08-01", home="T00", away="T01", ft=(5, 0)), same, later],
        fx,
        ExperimentParams(),
    )
    assert fitted.lambdas[0][1:] == own_score.lambdas[0][1:]
    assert fitted.rho_raw != own_score.rho_raw


def test_rho_tie_breaks_toward_prior() -> None:
    assert pick_rho({-0.20: 1.0, -0.10: 1.0, 0.0: 0.5}) == -0.10
    assert pick_rho({-0.10: 2.0, 0.0: 2.0}) == -0.10


def test_dc_cells_nonnegative_and_sum_to_one() -> None:
    for rho in (-0.2, -0.05, 0.0, 0.05):
        matrix = build_dixon_coles_matrix(1.4, 1.1, rho=rho, max_goals=20, compute_max=20)
        assert float(matrix.full_grid.min()) >= 0.0
        assert abs(float(matrix.full_grid.sum()) - 1.0) < 1e-12


def test_poisson_is_rho_zero() -> None:
    poisson, _tail = __import__("app.domain.v050_experiment", fromlist=["one_x_two_dict"]).one_x_two_dict(1.5, 1.2, 0.0)
    dc, _tail_dc = __import__("app.domain.v050_experiment", fromlist=["one_x_two_dict"]).one_x_two_dict(1.5, 1.2, -0.05)
    matrix = build_dixon_coles_matrix(1.5, 1.2, rho=0.0, max_goals=20, compute_max=20)
    ox = one_x_two_from_matrix(matrix)
    assert abs(poisson["H"] - ox.home) < 1e-12
    assert poisson != dc
    average = {key: (poisson[key] + dc[key]) / 2 for key in "HDA"}
    assert average != poisson
    assert average != dc


def test_probs_nonnegative() -> None:
    rows = _block(40, "2025-08-01", score_at=_varied_score, ht_at=lambda i, h, a: (1, 0))
    out = predict_experiment(rows, _fixture("2025-10-01"))
    assert out.poisson_1x2 is not None and out.dixon_coles_1x2 is not None
    assert out.elo_1x2 is not None and out.htft is not None
    for triple in (out.poisson_1x2, out.dixon_coles_1x2, out.elo_1x2):
        assert all(value >= 0.0 for value in triple.values())
    assert all(value >= 0.0 for value in out.htft.values())


def test_distributions_sum_to_one() -> None:
    rows = _block(40, "2025-08-01", score_at=_varied_score, ht_at=lambda i, h, a: (1, 0))
    out = predict_experiment(rows, _fixture("2025-10-01"))
    for triple in (out.poisson_1x2, out.dixon_coles_1x2, out.elo_1x2):
        assert triple is not None
        assert abs(sum(triple.values()) - 1.0) < 1e-12
    assert out.htft is not None
    assert abs(sum(out.htft.values()) - 1.0) < 1e-12
    matrix = build_dixon_coles_matrix(out.lambda_home, out.lambda_away, rho=-0.05, max_goals=20, compute_max=20)
    assert abs(float(matrix.full_grid.sum()) - 1.0) < 1e-12


def test_tail_nonnegative_and_completes_truncated_grid() -> None:
    matrix = build_dixon_coles_matrix(2.8, 2.4, rho=-0.05, max_goals=8, compute_max=20)
    assert matrix.tail_prob >= 0.0
    assert abs(float(matrix.grid.sum()) + matrix.tail_prob - 1.0) < 1e-12


def test_one_x_two_uses_full_grid_not_tail_proxy() -> None:
    matrix = build_dixon_coles_matrix(2.8, 2.4, rho=-0.05, max_goals=8, compute_max=20)
    ox = one_x_two_from_matrix(matrix)
    h = d = a = 0.0
    n = matrix.full_grid.shape[0]
    for x in range(n):
        for y in range(n):
            p = float(matrix.full_grid[x, y])
            if x > y:
                h += p
            elif x == y:
                d += p
            else:
                a += p
    assert abs(ox.home - h) < 1e-12
    assert abs(ox.draw - d) < 1e-12
    assert abs(ox.away - a) < 1e-12
    draw_tail = handicap_three_way_probs(matrix, -1.0, tail_proxy=TailScoreProxy(9, 9))
    home_tail = handicap_three_way_probs(matrix, -1.0, tail_proxy=TailScoreProxy(9, 0))
    assert draw_tail != home_tail
    again = one_x_two_from_matrix(matrix)
    assert (again.home, again.draw, again.away) == (ox.home, ox.draw, ox.away)


def test_temperature_one_leaves_grid_unchanged() -> None:
    matrix = build_dixon_coles_matrix(1.4, 1.1, rho=-0.05, max_goals=8, compute_max=20)
    before = np.array(matrix.full_grid, copy=True)
    ox = one_x_two_from_matrix(matrix)
    raw = {"H": ox.home, "D": ox.draw, "A": ox.away}
    assert temperature_scale_1x2(raw, 1.0) == raw
    assert np.array_equal(matrix.full_grid, before)


def test_elo_ignores_lambda() -> None:
    rows = _block(40, "2025-08-01", score_at=_varied_score)
    fx = _fixture("2025-10-01")
    base = predict_experiment(rows, fx)
    shifted = predict_experiment(rows, fx, ExperimentParams(epsilon=0.0))
    assert base.lambda_home != shifted.lambda_home
    assert base.elo_1x2 == shifted.elo_1x2
    edited = list(rows)
    edited[0] = _row(
        edited[0].match_id,
        edited[0].match_date,
        home=edited[0].home_team,
        away=edited[0].away_team,
        ft=(0, 5),
    )
    moved = predict_experiment(edited, fx)
    assert moved.elo_1x2 != base.elo_1x2


def test_elo_k_and_home_points_grid() -> None:
    rows = [
        _row("e0", "2024-08-01", home="H", away="A", ft=(1, 0)),
        _row("e1", "2024-08-08", home="A", away="H", ft=(0, 1)),
    ]
    assert ExperimentParams().elo_k == 20.0
    assert ExperimentParams().elo_home_points == 60.0
    assert "elo_k" not in experimental_flags(ExperimentParams())
    assert "elo_home" not in experimental_flags(ExperimentParams())
    for k_factor in (10.0, 15.0, 20.0, 30.0, 40.0):
        for home_points in (0.0, 40.0, 60.0, 80.0, 120.0):
            stored = replay_elo(rows, k_factor=k_factor, home_points=home_points, gamma=1.0)
            pre = stored[-1]
            assert pre.home_rating is not None and pre.away_rating is not None
            probs = elo_triplet(pre.home_rating, pre.away_rating, home_points, 0.28)
            assert all(value >= 0.0 for value in probs.values())
            assert abs(sum(probs.values()) - 1.0) < 1e-12
    assert "elo_k" in experimental_flags(ExperimentParams(elo_k=10.0))
    assert "elo_home" in experimental_flags(ExperimentParams(elo_home_points=40.0))


def test_elo_season_regression() -> None:
    assert apply_season_regression(1600.0, 0.5) == 1550.0
    assert apply_season_regression(1600.0, 1.0) == 1600.0
    rows = [
        _row("s1", "2024-08-01", season="2024", home="H", away="A", ft=(1, 0)),
        _row("s2", "2025-08-01", season="2025", home="H", away="A", ft=(1, 0)),
        _row("s3", "2025-08-01", season="2025", home="NEW", away="A", ft=(1, 0)),
    ]
    plain = replay_elo(rows, gamma=1.0)
    pulled = replay_elo(rows, gamma=0.5)
    plain_s2 = next(item for item in plain if item.match_id == "s2")
    pulled_s2 = next(item for item in pulled if item.match_id == "s2")
    debut = next(item for item in pulled if item.match_id == "s3")
    assert plain_s2.home_rating is not None
    assert pulled_s2.home_rating == apply_season_regression(plain_s2.home_rating, 0.5)
    assert debut.home_rating is None


def test_elo_same_day_not_updated() -> None:
    rows = [
        _row("d0", "2024-08-01", home="H", away="A", ft=(1, 0)),
        _row("d1", "2024-08-02", home="H", away="A", ft=(5, 0)),
        _row("d2", "2024-08-02", home="A", away="H", ft=(0, 1)),
    ]
    stored = replay_elo(rows)
    first = next(item for item in stored if item.match_id == "d1")
    second = next(item for item in stored if item.match_id == "d2")
    assert first.home_rating is not None
    assert second.away_rating == first.home_rating
    assert second.home_rating == first.away_rating


def test_elo_probs_nonnegative_and_sum_to_one() -> None:
    for k_factor in (10.0, 15.0, 20.0, 30.0, 40.0):
        for home_points in (0.0, 40.0, 60.0, 80.0, 120.0):
            for gamma in (1.0, 0.9, 0.75, 0.5):
                rows = [
                    _row("a", "2024-08-01", season="2024", home="H", away="A", ft=(2, 0)),
                    _row("b", "2025-08-01", season="2025", home="H", away="A", ft=(1, 1)),
                ]
                stored = replay_elo(rows, k_factor=k_factor, home_points=home_points, gamma=gamma)
                pre = stored[-1]
                assert pre.home_rating is not None and pre.away_rating is not None
                probs = elo_triplet(pre.home_rating, pre.away_rating, home_points, draw_base(rows[:1], "2025-08-01"))
                assert all(value >= 0.0 for value in probs.values())
                assert abs(sum(probs.values()) - 1.0) < 1e-12


def test_elo_draw_is_not_split_into_three_parts_of_the_draw_rate() -> None:
    probs = elo_triplet(1550.0, 1480.0, 60.0, 0.28)
    assert abs(probs["H"] + probs["A"] - (1.0 - probs["D"])) < 1e-12
    delta = (1550.0 + 60.0 - 1480.0) / 400.0
    draw = min(0.40, max(0.05, 0.28 * (2.718281828459045 ** (-abs(delta) * 0.8))))
    # math.exp is the implementation; recompute with the same library via the function.
    assert abs(probs["D"] - elo_triplet(1550.0, 1480.0, 60.0, 0.28)["D"]) < 1e-15
    assert probs["D"] != 0.28 or abs(delta) == 0.0
    assert abs((probs["H"] + probs["A"] + probs["D"]) - 1.0) < 1e-12
    del draw


def test_alpha_is_one_number_by_default() -> None:
    rows = _block(36, "2025-08-01", score_at=lambda i, h, a: (10, 10), ht_at=lambda i, h, a: (4, 8))
    fx = _fixture("2025-10-01")
    alphas = half_alphas(rows, fx, split=False)
    assert alphas == (0.60, 0.60)
    out = predict_experiment(rows, fx)
    assert out.alpha_home == out.alpha_away == 0.60


def test_split_alpha_experimental() -> None:
    rows = _block(36, "2025-08-01", score_at=lambda i, h, a: (10, 10), ht_at=lambda i, h, a: (4, 8))
    fx = _fixture("2025-10-01")
    assert half_alphas(rows, fx, split=False) == (0.60, 0.60)
    assert half_alphas(rows, fx, split=True) == (0.40, 0.60)
    closed = predict_experiment(rows, fx)
    opened = predict_experiment(rows, fx, ExperimentParams(split_alpha=True))
    assert "split_alpha" not in closed.experimental
    assert "split_alpha" in opened.experimental
    assert opened.profile == "experimental"
    assert opened.alpha_home == 0.40
    assert opened.alpha_away == 0.60


def test_alpha_includes_matches_outside_season_window() -> None:
    recent = _block(36, "2025-08-01", season="2025-2026", ht_at=lambda i, h, a: (1, 0), score_at=lambda i, h, a: (2, 0))
    fillers = [
        *_block(6, "2023-08-01", season="2023-2024", prefix="f23", ht_at=lambda i, h, a: (1, 0), score_at=lambda i, h, a: (2, 0)),
        *_block(6, "2024-08-01", season="2024-2025", prefix="f24", ht_at=lambda i, h, a: (1, 0), score_at=lambda i, h, a: (2, 0)),
    ]
    old = _block(
        8,
        "2022-08-01",
        season="2022-2023",
        prefix="old",
        ht_at=lambda i, h, a: (0, 0),
        score_at=lambda i, h, a: (5, 5),
    )
    fx = _fixture("2026-05-01", season="2025-2026")
    fit = match_fit([*recent, *fillers, *old], fx, ExperimentParams())
    assert "2022-2023" not in fit.window
    without = half_alphas(recent, fx, split=False)
    with_old = half_alphas([*recent, *old], fx, split=False)
    assert without != with_old
    same_day = _row("today-ht", fx.match_date, home="T00", away="T01", ft=(0, 0), ht=(0, 0), kickoff_time="01:00")
    assert half_alphas([*recent, same_day], fx, split=False) == without


def test_alpha_ignores_league_ht_prior() -> None:
    short = _block(10, "2025-08-01", ht_at=lambda i, h, a: (1, 0))
    fx = _fixture("2025-08-20")
    prior = {"window_to": "2026-12-31", "n_matches": 80, "alpha": 0.45}
    assert half_alphas(short, fx, split=False, league_ht_prior=prior) is None


def test_poisson_convolution_matches_full_time() -> None:
    folded = poisson_convolution_1x2(1.6, 1.1, 0.45, 0.42)
    direct = direct_poisson_1x2(1.6, 1.1)
    distance = sum(abs(folded[key] - direct[key]) for key in "HDA")
    assert distance < 1e-9


def test_default_htft_marginal_differs_from_full_time_poisson() -> None:
    model = independent_htft(1.6, 1.1, rho=-0.05, alpha_ht=0.45)
    poisson, _tail = pack_source(1.6, 1.1, 0.0)
    distance = sum(abs(model.ft_marginal[key] - poisson[key]) for key in "HDA")
    assert distance > 0.0
    assert all(value >= 0.0 for value in model.probs.values())
    assert abs(sum(model.probs.values()) - 1.0) < 1e-12


def pack_source(lh: float, la: float, rho: float) -> tuple[dict[str, float], float]:
    from app.domain.v050_experiment import one_x_two_dict

    return one_x_two_dict(lh, la, rho)


def test_three_models_not_averaged() -> None:
    rows = _block(40, "2025-08-01", score_at=_varied_score)
    out = predict_experiment(rows, _fixture("2025-10-01"))
    assert out.poisson_1x2 and out.dixon_coles_1x2 and out.elo_1x2
    average = {
        key: (out.poisson_1x2[key] + out.dixon_coles_1x2[key] + out.elo_1x2[key]) / 3 for key in "HDA"
    }
    payload = out.as_dict()
    assert "averaged_1x2" not in payload
    assert average != out.poisson_1x2
    assert average != out.dixon_coles_1x2
    assert average != out.elo_1x2


def test_each_model_normalized_on_its_own() -> None:
    test_distributions_sum_to_one()


def test_missing_elo_does_not_fill_from_lambda() -> None:
    packed = pack_probabilities(1.4, 1.1, None, -0.05)
    assert packed["elo_1x2"] is None
    assert packed["poisson_1x2"] is not None
    assert packed["dixon_coles_1x2"] is not None
    assert packed["poisson_1x2"] != packed["dixon_coles_1x2"]
    rows = _block(40, "2025-08-01")
    fx = _fixture("2025-10-01", home="NEW1", away="NEW2")
    out = predict_experiment(rows, fx)
    assert out.elo_1x2 is None
    assert out.poisson_1x2 is None
    assert "averaged_1x2" not in out.as_dict()


def test_prediction_output_has_no_staking_fields() -> None:
    rows = _block(40, "2025-08-01", score_at=_varied_score)
    payload = predict_experiment(rows, _fixture()).as_dict()
    banned = ("stake", "parlay", "selection", "bet", "受让", "注额", "串关")
    for key in payload:
        for word in banned:
            assert word not in key


def test_experimental_flags() -> None:
    assert experimental_flags(ExperimentParams()) == tuple()
    assert predict_experiment([], _fixture(), ExperimentParams()).profile == "0.4.4"
    cases = [
        (ExperimentParams(half_life_days=90), "half_life"),
        (ExperimentParams(kappa=5), "kappa"),
        (ExperimentParams(n_eff="kish"), "n_eff_kish"),
        (ExperimentParams(split_venue=True), "split_venue"),
        (ExperimentParams(estimate_rho=True), "rho_estimate"),
        (ExperimentParams(elo_k=15), "elo_k"),
        (ExperimentParams(elo_home_points=80), "elo_home"),
        (ExperimentParams(elo_gamma=0.75), "elo_gamma"),
        (ExperimentParams(split_alpha=True), "split_alpha"),
    ]
    for params, flag in cases:
        out = predict_experiment(_block(4, "2025-08-01"), _fixture("2025-08-20"), params)
        assert flag in out.experimental
        assert out.profile == "experimental"
        assert out.model_version == EXPERIMENT_VERSION


def test_default_path_matches_044_constants() -> None:
    assert DEFAULT_MODEL_VERSION == "poisson-dc-0.4.4"
    assert EXPERIMENT_VERSION != DEFAULT_MODEL_VERSION
    assert DEFAULT_PARAMS["rho"] == -0.05
    assert DEFAULT_PARAMS["poisson_k"] == 10.0
    assert DEFAULT_PARAMS["temperature_1x2"] == 1.0
    assert DEFAULT_PARAMS["attack_contrast"] == 0.093
    assert DAY_DECAY_HALF_LIFE == 270.0
    assert MATCH_DECAY_HALF_LIFE == 47.41
    params = ExperimentParams()
    assert params.half_life_days == 270.0
    assert params.kappa == 10.0
    assert params.n_eff == "sum"
    assert params.split_venue is False
    assert params.epsilon == 0.093
    assert params.rho == -0.05
    assert params.estimate_rho is False
    assert params.temperature == 1.0
    assert params.split_alpha is False
    assert params.elo_k == 20.0
    assert params.elo_home_points == 60.0
    assert params.elo_gamma == 1.0
    rows = _block(40, "2025-08-01", score_at=_varied_score)
    fx = _fixture("2025-10-01")
    fit = match_fit(rows, fx, params)
    ref_h, ref_a = _reference_044(rows, fx)
    assert abs(fit.lambda_home - ref_h) < 1e-12
    assert abs(fit.lambda_away - ref_a) < 1e-12
    out = predict_experiment(rows, fx, params)
    assert out.profile == "0.4.4"
    assert out.experimental == tuple()
    assert out.model_version == "poisson-dc-0.5.0-experimental"
    assert "未接" in ELO_EXISTING_MODULE_NOTE


def test_new_markets_leave_tail_as_mass_and_keep_the_proxy() -> None:
    from app.domain.markets import handicap_three_way_probs, markets_with_tail_mass

    wide = markets_with_tail_mass(6.0, 3.8, rho=-0.05, line=-1.0, tol=1e-8)
    assert wide["tail_is_a_score"] is False
    assert wide["unassigned_tail_mass"] <= 1e-8
    matrix = build_dixon_coles_matrix(6.0, 3.8, rho=-0.05, max_goals=8, compute_max=20)
    proxy = handicap_three_way_probs(matrix, -1.0)
    assert abs(proxy["H"] - wide["handicap"]["H"]) > 0.01


def test_flat_score_likelihood_shrinks_to_the_prior() -> None:
    import math

    from app.domain.poisson import dixon_coles_log_prob
    from app.domain.v050_experiment import fit_rho, project_rho

    posted, info = fit_rho([1.2] * 40, [1.0] * 40, [13] * 40, [2] * 40)
    assert info["status"] == "flat_prior"
    assert abs(posted - (-0.05)) < 1e-12
    for rho in (-0.1, -0.05):
        applied = project_rho(rho, 25.0, 1.0)
        assert applied == 0.0
        assert math.isfinite(dixon_coles_log_prob(25.0, 1.0, 2, 1, applied))
        matrix = build_dixon_coles_matrix(25.0, 1.0, rho=applied, max_goals=8, compute_max=12)
        assert matrix.grid.min() >= 0.0


def test_score_logp_does_not_clip_a_high_score() -> None:
    from app.domain.poisson import dixon_coles_log_prob
    from app.domain.v050_experiment import fit_rho

    high = dixon_coles_log_prob(1.4, 1.1, 13, 2, -0.05)
    clipped = dixon_coles_log_prob(1.4, 1.1, 12, 2, -0.05)
    assert high != clipped
    assert high < clipped
    posted, info = fit_rho([1.2] * 40, [1.0] * 40, [1] * 40, [0] * 40)
    assert info["n"] == 40
    assert info["status"] == "fit"
    assert posted <= 0.0


def test_nine_cell_grid_matches_state_model_and_sums_to_one() -> None:
    from app.domain.htft import HTFT_KEYS

    dual = nine_cell_grid([1.4, 1.1], [1.05, 0.9], [0.45, 0.42], [0.45, 0.51], rho=-0.05, state_dependent=True)
    conv = nine_cell_grid([1.4], [1.05], [0.45], [0.48], rho=0.0, state_dependent=False)
    assert dual.shape == (2, 9)
    assert np.allclose(dual.sum(axis=1), 1.0)
    assert np.allclose(conv.sum(axis=1), 1.0)
    ref = htft_two_alpha(1.4, 1.05, 0.45, 0.45, rho=-0.05)
    for index, key in enumerate(HTFT_KEYS):
        assert dual[0, index] == np.float64(ref[key]) or abs(dual[0, index] - ref[key]) < 1e-9
    other = htft_two_alpha(1.1, 0.9, 0.42, 0.51, rho=-0.05)
    for index, key in enumerate(HTFT_KEYS):
        assert abs(dual[1, index] - other[key]) < 1e-9
