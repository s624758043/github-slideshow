"""Poisson + Dixon-Coles score matrix — pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, factorial, lgamma
from typing import Iterable

import numpy as np


def _poisson_pmf(k: int, lam: float) -> float:
    if lam < 0:
        raise ValueError("lambda must be non-negative")
    if k < 0:
        return 0.0
    return exp(-lam) * (lam**k) / factorial(k)


def dixon_coles_tau(x: int, y: int, lh: float, la: float, rho: float) -> float:
    """Classic DC low-score correlation factor."""
    if x == 0 and y == 0:
        return 1.0 - lh * la * rho
    if x == 0 and y == 1:
        return 1.0 + lh * rho
    if x == 1 and y == 0:
        return 1.0 + la * rho
    if x == 1 and y == 1:
        return 1.0 - rho
    return 1.0


@dataclass(frozen=True)
class ScoreMatrix:
    """0..max_goals grid + residual tail; probs sum to ~1."""

    lambda_home: float
    lambda_away: float
    rho: float
    max_goals: int
    grid: np.ndarray  # shape (max_goals+1, max_goals+1)
    tail_prob: float
    # Full internal grid used for market derivation (includes >max_goals cells)
    full_grid: np.ndarray

    def cell(self, home: int, away: int) -> float:
        if 0 <= home <= self.max_goals and 0 <= away <= self.max_goals:
            return float(self.grid[home, away])
        raise KeyError((home, away))

    def total_probability(self) -> float:
        return float(self.grid.sum() + self.tail_prob)

    def iter_cells(self) -> Iterable[tuple[int, int, float]]:
        for i in range(self.max_goals + 1):
            for j in range(self.max_goals + 1):
                yield i, j, float(self.grid[i, j])


def build_dixon_coles_matrix(
    lambda_home: float,
    lambda_away: float,
    *,
    rho: float = -0.05,
    max_goals: int = 8,
    compute_max: int = 20,
) -> ScoreMatrix:
    """Build DC-corrected joint score distribution.

    Stores 0..max_goals cells; tail = P(X>max or Y>max) from the compute_max grid
    residual (plus any mass beyond compute_max approximated into tail).
    """
    if compute_max < max_goals:
        raise ValueError("compute_max must be >= max_goals")

    full = np.zeros((compute_max + 1, compute_max + 1), dtype=float)
    for x in range(compute_max + 1):
        px = _poisson_pmf(x, lambda_home)
        for y in range(compute_max + 1):
            py = _poisson_pmf(y, lambda_away)
            tau = dixon_coles_tau(x, y, lambda_home, lambda_away, rho)
            full[x, y] = max(0.0, tau * px * py)

    # Renormalize full grid so truncated support sums to 1 (standard practical approach)
    s = full.sum()
    if s <= 0:
        raise ValueError("degenerate score matrix")
    full /= s

    grid = full[: max_goals + 1, : max_goals + 1].copy()
    tail = float(1.0 - grid.sum())
    # Numerical safety
    if tail < 0 and abs(tail) < 1e-12:
        tail = 0.0
    return ScoreMatrix(
        lambda_home=lambda_home,
        lambda_away=lambda_away,
        rho=rho,
        max_goals=max_goals,
        grid=grid,
        tail_prob=tail,
        full_grid=full,
    )


def dixon_coles_log_prob(lambda_home, lambda_away, home_goals, away_goals, rho: float):
    """Log probability of the actual score.

    Independent Poisson log pmf, plus log tau on the four low cells. Every
    other cell has tau 1. The normalizer is the closed form that adds those
    four corrections to 1, so a large score is not moved onto a smaller grid.
    """
    import numpy as np

    lh = np.asarray(lambda_home, dtype=np.float64)
    la = np.asarray(lambda_away, dtype=np.float64)
    yh = np.asarray(home_goals)
    ya = np.asarray(away_goals)
    scalar = lh.ndim == 0
    lh = np.atleast_1d(lh)
    la = np.atleast_1d(la)
    yh = np.atleast_1d(yh).astype(np.int64)
    ya = np.atleast_1d(ya).astype(np.int64)
    rho = float(rho)

    def log_pmf(k, lam):
        lam = np.maximum(lam, 1e-12)
        kf = k.astype(np.float64)
        log_fact = np.array([lgamma(int(v) + 1) for v in k.ravel()], dtype=np.float64).reshape(k.shape)
        return -lam + kf * np.log(lam) - log_fact

    def pmf_at(k, lam):
        return np.exp(log_pmf(np.full(lam.shape, k, dtype=np.int64), lam))

    p00 = pmf_at(0, lh) * pmf_at(0, la)
    p01 = pmf_at(0, lh) * pmf_at(1, la)
    p10 = pmf_at(1, lh) * pmf_at(0, la)
    p11 = pmf_at(1, lh) * pmf_at(1, la)
    t00 = 1.0 - lh * la * rho
    t01 = 1.0 + lh * rho
    t10 = 1.0 + la * rho
    t11 = 1.0 - rho
    feasible = (t00 > 0.0) & (t01 > 0.0) & (t10 > 0.0) & (t11 > 0.0)
    zeta = 1.0 + (t00 - 1.0) * p00 + (t01 - 1.0) * p01 + (t10 - 1.0) * p10 + (t11 - 1.0) * p11
    tau = np.ones(lh.shape, dtype=np.float64)
    tau = np.where((yh == 0) & (ya == 0), t00, tau)
    tau = np.where((yh == 0) & (ya == 1), t01, tau)
    tau = np.where((yh == 1) & (ya == 0), t10, tau)
    tau = np.where((yh == 1) & (ya == 1), t11, tau)
    log_p = np.log(np.maximum(tau, 1e-15)) + log_pmf(yh, lh) + log_pmf(ya, la) - np.log(np.maximum(zeta, 1e-15))
    log_p = np.where(feasible, log_p, -np.inf)
    if scalar:
        return float(log_p[0])
    return log_p
