"""League calibration stays inside one league. Descriptive rates are not parameters."""

from app.domain.league_scope import (
    MODEL_FAMILIES,
    ForeignLeagueCalibrationError,
    assert_samples_allowed,
    bind_calibration,
    family_for_league,
)


def test_big_five_parameters_cannot_calibrate_j1() -> None:
    try:
        bind_calibration(
            "J1 League",
            {"fitted": True, "fitted_on": "Premier League", "alpha_ht": 0.41},
        )
    except ForeignLeagueCalibrationError:
        return
    raise AssertionError("J1 accepted a Premier League parameter pack")


def test_structural_default_is_not_a_fitted_pack() -> None:
    params = bind_calibration("K League 1")
    assert params["fitted"] is False
    assert params["fitted_on"] is None
    assert params["calibration_league"] == "K League 1"
    assert params["alpha_ht"] == 0.45


def test_kl1_family_refuses_european_samples() -> None:
    family = family_for_league("K League 1")
    assert family == "kl1_htft_goals"
    assert_samples_allowed(family, ["K League 1"])
    try:
        assert_samples_allowed(family, ["K League 1", "Premier League", "La Liga"])
    except ForeignLeagueCalibrationError:
        return
    raise AssertionError("K League 1 family accepted big-five samples")


def test_special_2026_is_not_the_regular_j1_family() -> None:
    assert family_for_league("J1百年構想") is None
    assert family_for_league("J2・J3百年構想") is None
    assert MODEL_FAMILIES["j1_home_advantage"]["status"] == "not_fitted"
    assert MODEL_FAMILIES["j2_venue_difference"]["status"] == "not_fitted"
    assert MODEL_FAMILIES["kl2_upset"]["status"] == "not_fitted"


def test_domain_league_scope_does_not_import_adapters() -> None:
    import inspect

    import app.domain.league_scope as league_scope

    assert "app.adapters" not in inspect.getsource(league_scope)
