"""Handicap settlement — pure functions, JC-style lines on home team."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Literal


class HandicapThreeWay(str, Enum):
    WIN = "H"
    DRAW = "D"
    LOSE = "A"


class QuarterOutcome(str, Enum):
    WIN = "win"
    WIN_HALF = "win_half"
    PUSH = "push"
    LOSE_HALF = "lose_half"
    LOSE = "lose"


def margin(home_goals: int, away_goals: int, line: float) -> float:
    """Adjusted home margin: (X - Y) + line. line=-1 means home gives 1 goal."""
    return (home_goals - away_goals) + line


def is_quarter_line(line: float) -> bool:
    frac = abs(line) % 1.0
    return abs(frac - 0.25) < 1e-9 or abs(frac - 0.75) < 1e-9


def split_quarter_line(line: float) -> tuple[float, float]:
    """Asian quarter line → two half-stakes.

    -0.25 → (0.0, -0.5); -0.75 → (-0.5, -1.0);
    +0.25 → (0.0, +0.5); +0.75 → (+0.5, +1.0).
    """
    if not is_quarter_line(line):
        raise ValueError(f"not a quarter line: {line}")
    sign = 1.0 if line >= 0 else -1.0
    mag = abs(line)
    frac = mag - math.floor(mag)
    if abs(frac - 0.25) < 1e-9:
        lo, hi = float(math.floor(mag)), float(math.floor(mag)) + 0.5
    elif abs(frac - 0.75) < 1e-9:
        lo, hi = float(math.floor(mag)) + 0.5, float(math.floor(mag)) + 1.0
    else:
        raise ValueError(f"not a quarter line: {line}")
    return (sign * lo, sign * hi)


def settle_handicap_three_way(
    home_goals: int, away_goals: int, line: float
) -> HandicapThreeWay:
    """Integer / half-ball three-way result. Quarter lines not allowed here."""
    if is_quarter_line(line):
        raise ValueError("use settle_handicap_quarter for *.25/*.75 lines")
    m = margin(home_goals, away_goals, line)
    if m > 0:
        return HandicapThreeWay.WIN
    if m < 0:
        return HandicapThreeWay.LOSE
    return HandicapThreeWay.DRAW


def settle_half_line(
    home_goals: int, away_goals: int, line: float
) -> Literal["win", "push", "lose"]:
    m = margin(home_goals, away_goals, line)
    if m > 0:
        return "win"
    if m < 0:
        return "lose"
    return "push"


def settle_handicap_quarter(
    home_goals: int, away_goals: int, line: float
) -> QuarterOutcome:
    """HC-08: split into two half-stakes; combine to win/win_half/push/lose_half/lose."""
    leg_a, leg_b = split_quarter_line(line)
    ra = settle_half_line(home_goals, away_goals, leg_a)
    rb = settle_half_line(home_goals, away_goals, leg_b)
    score = {"win": 1.0, "push": 0.0, "lose": -1.0}
    avg = 0.5 * (score[ra] + score[rb])
    if avg == 1.0:
        return QuarterOutcome.WIN
    if avg == 0.5:
        return QuarterOutcome.WIN_HALF
    if avg == 0.0:
        return QuarterOutcome.PUSH
    if avg == -0.5:
        return QuarterOutcome.LOSE_HALF
    return QuarterOutcome.LOSE


@dataclass(frozen=True)
class TailScoreProxy:
    """HC-10: proxy score for the aggregated >8 tail bucket in settlement.

    Uses (9, 9) so the tail mass contributes as a draw on 1X2 / integer handicap
    with line 0; documented and locked by unit tests.
    """

    home_goals: int = 9
    away_goals: int = 9
