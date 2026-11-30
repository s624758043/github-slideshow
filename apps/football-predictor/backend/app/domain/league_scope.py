"""Per-league calibration scope. Europe and Asia share a database, not parameters."""

from __future__ import annotations

from typing import Iterable, Mapping

# Structural constants only. They are not estimates fitted on the big five.
STRUCTURAL_DEFAULTS = {
    "rho": -0.05,
    "kappa": 5.0,
    "alpha_ht": 0.45,
    "max_goals": 8,
    "compute_max": 20,
}

BIG_FIVE = frozenset(
    {"Premier League", "La Liga", "Bundesliga", "Serie A", "Ligue 1"}
)

# Future model families. status stays not_fitted until that league is calibrated
# on its own matches. None of these may read another league's samples.
MODEL_FAMILIES: dict[str, dict[str, object]] = {
    "j1_home_advantage": {
        "leagues": frozenset({"J1 League"}),
        "status": "not_fitted",
        "question": "J1 主场优势",
    },
    "j2_venue_difference": {
        "leagues": frozenset({"J2 League"}),
        "status": "not_fitted",
        "question": "J2 主客场差异",
    },
    "kl1_htft_goals": {
        "leagues": frozenset({"K League 1"}),
        "status": "not_fitted",
        "question": "K League 1 上下半场进球",
    },
    "kl2_upset": {
        "leagues": frozenset({"K League 2"}),
        "status": "not_fitted",
        "question": "K League 2 爆冷概率",
    },
}

# 2026 special competitions stay outside the regular J1/J2 families.
SEPARATE_COMPETITIONS = frozenset({"J1百年構想", "J2・J3百年構想"})


class ForeignLeagueCalibrationError(ValueError):
    """Raised when a league would inherit another league's fitted parameters or samples."""


def family_for_league(league_code: str) -> str | None:
    for name, spec in MODEL_FAMILIES.items():
        leagues = spec["leagues"]
        if isinstance(leagues, frozenset) and league_code in leagues:
            return name
    return None


def allowed_sample_leagues(family: str) -> frozenset[str]:
    spec = MODEL_FAMILIES[family]
    leagues = spec["leagues"]
    if not isinstance(leagues, frozenset):
        raise KeyError(family)
    return leagues


def assert_samples_allowed(family: str, sample_leagues: Iterable[str]) -> None:
    allowed = allowed_sample_leagues(family)
    foreign = sorted({league for league in sample_leagues if league not in allowed})
    if foreign:
        raise ForeignLeagueCalibrationError(
            f"{family} may only use {sorted(allowed)}; refused {foreign}"
        )


def bind_calibration(league_code: str, params: Mapping[str, object] | None = None) -> dict[str, object]:
    """Attach parameters to one league. A pack fitted on another league is refused.

    Unfitted structural defaults are allowed. They are not a big-five estimate.
    """
    merged: dict[str, object] = {**STRUCTURAL_DEFAULTS, **dict(params or {})}
    fitted_on = merged.get("fitted_on")
    fitted = bool(merged.get("fitted"))
    if fitted and not fitted_on:
        raise ForeignLeagueCalibrationError("fitted parameters must name fitted_on")
    if fitted_on not in (None, "", league_code):
        raise ForeignLeagueCalibrationError(
            f"parameters fitted on {fitted_on} cannot calibrate {league_code}"
        )
    merged["calibration_league"] = league_code
    merged["fitted"] = fitted
    merged["fitted_on"] = fitted_on or None
    merged["calibration_status"] = "fitted_on_this_league" if fitted else "structural_default_not_fitted"
    return merged
