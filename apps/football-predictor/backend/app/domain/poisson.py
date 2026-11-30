"""Poisson + Dixon-Coles score matrix — pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, factorial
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
