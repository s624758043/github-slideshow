"""Independent checks for the 0.5.1 grid cap and Dixon-Coles domain.

The reference formulas below are written out here. They do not call the
production score function to decide the expected value.
"""

from __future__ import annotations

from math import exp

import pytest

from app.application.predict import DEFAULT_PARAMS
from app.application.rc051_forecast import _matrix_view
from app.domain.rc051_score import HARD_CAP, TAIL_EPS, ScoreStatusError, score_cells, tau_report


def ref_tau(x: int, y: int, lh: float, la: float, rho: float) -> float:
    if x == 0 and y == 0:
        return 1.0 - lh * la * rho
    if x == 0 and y == 1:
        return 1.0 + lh * rho
    if x == 1 and y == 0:
        return 1.0 + la * rho
    if x == 1 and y == 1:
        return 1.0 - rho
    return 1.0


def ref_probs(lam: float, limit: int) -> list[float]:
    probability = exp(-lam)
    values = [probability]
    for goals in range(limit):
        probability = probability * lam / (goals + 1)
        values.append(probability)
    return values


def ref_delta(lh: float, la: float, rho: float) -> float:
    home = ref_probs(lh, 1)
    away = ref_probs(la, 1)
    return sum(
        (ref_tau(x, y, lh, la, rho) - 1.0) * home[x] * away[y]
        for x, y in ((0, 0), (0, 1), (1, 0), (1, 1))
    )


def ref_omitted(lh: float, la: float, limit: int) -> float:
    home = sum(ref_probs(lh, limit))
    away = sum(ref_probs(la, limit))
    return 1.0 - home * away


def test_four_cell_correction_sums_to_zero_inside_the_domain():
    for lh, la in ((1.4, 1.1), (4.0, 0.8), (20.0, 20.0), (0.2, 19.9)):
        assert abs(ref_delta(lh, la, -0.05)) < 1e-12


def test_domain_bound_for_baseline_rho():
    assert DEFAULT_PARAMS["rho"] == -0.05
    report = tau_report(20.0, 20.0, -0.05)
    assert report["tau"]["0-1"] == 0.0
    assert report["tau"]["1-0"] == 0.0
    assert report["non_negative"] is True
    assert ref_tau(0, 1, 20.0, 1.0, -0.05) == 0.0
    assert ref_tau(0, 1, 20.0 + 1e-6, 1.0, -0.05) < 0.0


def test_lambda_20_is_published_and_conserves_mass():
    cells, omitted, limit = score_cells(20.0, 1.5, rho=-0.05)
    assert limit <= HARD_CAP
    assert max(x for x, _y in cells) == limit
    assert omitted <= TAIL_EPS
    assert abs(sum(cells.values()) + omitted - 1.0) < 1e-9
    assert min(cells.values()) >= 0.0
    assert cells[(0, 1)] == 0.0


def test_negative_tau_is_refused_without_clipping():
    lh = 21.0
    expected = ref_tau(0, 1, lh, 1.2, -0.05)
    assert expected < 0.0
    with pytest.raises(ScoreStatusError) as caught:
        score_cells(lh, 1.2, rho=-0.05)
    assert caught.value.status == "MODEL_OUT_OF_DOMAIN"
    assert caught.value.detail["published"] is False
    assert caught.value.detail["negative_tau"]["0-1"] == pytest.approx(expected)
    view = _matrix_view(lh, 1.2, -0.05, None)
    assert view["status"] == "MODEL_OUT_OF_DOMAIN"
    assert view["one_x_two"] is None
    assert view["probabilities"] is None
    assert view["reason"] != "LEAGUE_FT_INSUFFICIENT"


def test_grid_cap_reports_the_real_boundary_and_does_not_publish():
    for lh, la in ((60.0, 60.0), (60.0, 0.4), (0.4, 60.0)):
        expected = ref_omitted(lh, la, HARD_CAP)
        assert expected > TAIL_EPS
        with pytest.raises(ScoreStatusError) as caught:
            score_cells(lh, la, rho=0.0)
        assert caught.value.status == "INSUFFICIENT_PRECISION"
        assert caught.value.grid_limit == HARD_CAP
        assert caught.value.grid_limit != HARD_CAP + 4
        assert caught.value.omitted == pytest.approx(expected, rel=1e-9, abs=1e-9)
        assert caught.value.detail["published"] is False
        view = _matrix_view(lh, la, 0.0, -1)
        assert view["status"] == "INSUFFICIENT_PRECISION"
        assert view["grid_limit"] == HARD_CAP
        assert view["one_x_two"] is None
        assert "handicap" not in view


def test_in_domain_matrix_matches_the_reference_cell():
    lh, la, rho = 1.6, 1.1, -0.05
    cells, omitted, limit = score_cells(lh, la, rho=rho)
    home = ref_probs(lh, limit)
    away = ref_probs(la, limit)
    normaliser = 1.0 + ref_delta(lh, la, rho)
    expected = ref_tau(1, 1, lh, la, rho) * home[1] * away[1] / normaliser
    assert cells[(1, 1)] == pytest.approx(expected, abs=1e-12)
    assert omitted <= TAIL_EPS
    assert abs(sum(cells.values()) + omitted - 1.0) < 1e-9
