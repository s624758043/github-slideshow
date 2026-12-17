"""Pre-registered 0.5.0 experiment settings.

Defaults match poisson-dc-0.4.4. Nothing here is a production switch.
Snapshots must not carry odds, stakes, labels, or an ensemble weight.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from app.domain.strength import ATTACK_CONTRAST, DAY_DECAY_HALF_LIFE

PRODUCTION_VERSION = "poisson-dc-0.4.4"
BANNED_SNAPSHOT_KEYS = frozenset(
    {
        "odds",
        "stake",
        "staking",
        "label",
        "labels",
        "ensemble",
        "selection",
        "bet",
        "actual",
        "actual_result",
        "ft_home",
        "ft_away",
    }
)

HALF_LIVES = (90.0, 180.0, 270.0, 365.0, 540.0)
KAPPAS = (5.0, 10.0, 15.0, 20.0)
EPSILONS = (0.0, 0.093)
RHO_PRIOR = -0.05
RHO_SHRINK = 10.0
RHO_GRID = (-0.12, -0.08, -0.05, -0.02, 0.0)
L2_KAPPA = 10.0
ELO_K = 20.0
ELO_HOME = 60.0
ELO_GAMMA = 0.75
ELO_DRAW_SLOPE = 0.8


@dataclass(frozen=True)
class ExperimentSpec:
    """One pre-registered cell. Validation data must not add cells."""

    experiment_id: str
    family: str
    half_life_days: float = DAY_DECAY_HALF_LIFE
    kappa: float = 10.0
    n_eff: str = "sum"
    split_venue: bool = False
    epsilon: float = ATTACK_CONTRAST
    rho: float = RHO_PRIOR
    estimate_rho: bool = False
    opponent_l2: bool = False
    elo: bool = False
    elo_gamma: float = 1.0
    dual_alpha: bool = False
    poisson_convolution: bool = False

    def snapshot(self) -> dict:
        data = asdict(self)
        data["model_version"] = self.experiment_id
        data["production_default"] = self.experiment_id == "baseline-044"
        banned = BANNED_SNAPSHOT_KEYS.intersection(data)
        if banned:
            raise RuntimeError(f"snapshot contains {sorted(banned)}")
        return data


def pre_registered() -> tuple[ExperimentSpec, ...]:
    """Cells fixed before the 2026-09 exploratory window is read for a decision."""
    cells = [
        ExperimentSpec("baseline-044", "baseline"),
    ]
    for half_life in HALF_LIVES:
        cells.append(
            ExperimentSpec(
                f"half-life-{int(half_life)}",
                "half_life",
                half_life_days=half_life,
            )
        )
    for kappa in KAPPAS:
        cells.append(ExperimentSpec(f"kappa-{int(kappa)}", "kappa", kappa=kappa))
    cells.append(ExperimentSpec("n-eff-sum", "n_eff", n_eff="sum"))
    cells.append(ExperimentSpec("n-eff-kish", "n_eff", n_eff="kish"))
    cells.append(ExperimentSpec("venue-both", "venue", split_venue=False))
    cells.append(ExperimentSpec("venue-split", "venue", split_venue=True))
    cells.append(ExperimentSpec("epsilon-0", "epsilon", epsilon=0.0))
    cells.append(ExperimentSpec("epsilon-0093", "epsilon", epsilon=0.093))
    cells.append(ExperimentSpec("opponent-l2", "opponent_l2", opponent_l2=True))
    cells.append(ExperimentSpec("rho-shrunk", "rho", estimate_rho=True))
    cells.append(ExperimentSpec("elo-gamma-1", "elo", elo=True, elo_gamma=1.0))
    cells.append(ExperimentSpec("elo-k-10", "elo", elo=True))
    cells.append(ExperimentSpec("elo-k-30", "elo", elo=True))
    cells.append(ExperimentSpec("elo-home-0", "elo", elo=True))
    cells.append(ExperimentSpec("elo-home-120", "elo", elo=True))
    cells.append(ExperimentSpec("elo-gamma-075", "elo", elo=True, elo_gamma=ELO_GAMMA))
    cells.append(ExperimentSpec("elo-gamma-05", "elo", elo=True, elo_gamma=0.5))
    cells.append(ExperimentSpec("elo-draw-slope-06", "elo", elo=True))
    cells.append(ExperimentSpec("elo-draw-slope-10", "elo", elo=True))
    cells.append(ExperimentSpec("ht-dual-alpha", "htft", dual_alpha=True))
    cells.append(ExperimentSpec("ht-poisson-convolution", "htft", poisson_convolution=True))
    return tuple(cells)


def kish_effective_n(weights: list[float]) -> float:
    sw = math.fsum(weights)
    sw2 = math.fsum(w * w for w in weights)
    if sw2 <= 0.0:
        return 0.0
    return (sw * sw) / sw2


def shrunk_index(goals_w: float, weight_sum: float, mu: float, kappa: float, n_eff: float) -> tuple[float, float]:
    """Return raw rate/mu and the shrunk index. n_eff is sum(w) or Kish."""
    if weight_sum <= 0.0 or n_eff <= 0.0 or mu <= 0.0:
        return 1.0, 1.0
    raw = (goals_w / weight_sum) / mu
    shrunk = (goals_w / mu + kappa) / (n_eff + kappa) if n_eff == weight_sum else (
        (n_eff * raw + kappa) / (n_eff + kappa)
    )
    return raw, shrunk


def l2_beta(x: list[float], z: list[float], weights: list[float], kappa: float = L2_KAPPA) -> float:
    """Weighted slope of z on x, penalty kappa * beta^2, target 0."""
    xx = math.fsum(w * xi * xi for w, xi in zip(weights, x))
    xz = math.fsum(w * xi * zi for w, xi, zi in zip(weights, x, z))
    if xx + kappa <= 0.0:
        return 0.0
    return xz / (xx + kappa)


def shrink_rho(rho_raw: float, n_obs: int, kappa: float = RHO_SHRINK, prior: float = RHO_PRIOR) -> float:
    return (n_obs * rho_raw + kappa * prior) / (n_obs + kappa)


def tau_feasible(lambda_home: float, lambda_away: float, rho: float) -> bool:
    """Four low-score cells stay positive. Row is home goals, column is away goals."""
    if rho >= 1.0:
        return False
    return (
        1.0 - lambda_home * lambda_away * rho > 0.0
        and 1.0 + lambda_home * rho > 0.0
        and 1.0 + lambda_away * rho > 0.0
    )
