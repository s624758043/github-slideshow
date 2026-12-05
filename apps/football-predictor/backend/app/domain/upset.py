"""Upset metrics from 1X2 / HTFT — pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from app.domain.markets import OneXTwo

FavoriteSide = Literal["home", "away", "none"]


@dataclass(frozen=True)
class UpsetMetrics:
    favorite_side: FavoriteSide
    underdog_win: float
    favorite_not_win: float  # draw + underdog win
    favorite_drop_points: float  # default alias of favorite_not_win
    handicap_upset: Optional[float]
    ht_upset: Optional[float]
    htft_reverse: Optional[float]


def pick_favorite(ox: OneXTwo) -> FavoriteSide:
    if ox.home > ox.away and ox.home >= ox.draw:
        return "home"
    if ox.away > ox.home and ox.away >= ox.draw:
        return "away"
    return "none"


def compute_upset_metrics(
    ox: OneXTwo,
    *,
    handicap_line: Optional[float] = None,
    handicap_probs: Optional[dict[str, float]] = None,
    ht_1x2: Optional[dict[str, float]] = None,
    htft_probs: Optional[dict[str, float]] = None,
) -> UpsetMetrics:
    fav = pick_favorite(ox)
    if fav == "home":
        underdog_win = ox.away
        fav_win = ox.home
    elif fav == "away":
        underdog_win = ox.home
        fav_win = ox.away
    else:
        underdog_win = 0.0
        fav_win = 0.0

    favorite_not_win = ox.draw + underdog_win if fav != "none" else ox.draw

    handicap_upset = None
    if fav != "none" and handicap_probs is not None:
        # Favorite on handicap still loses the handicap market
        if fav == "home":
            handicap_upset = handicap_probs.get("A", 0.0)
        else:
            handicap_upset = handicap_probs.get("H", 0.0)

    ht_upset = None
    if fav != "none" and ht_1x2 is not None:
        if fav == "home":
            ht_upset = ht_1x2.get("D", 0.0) + ht_1x2.get("A", 0.0)
        else:
            ht_upset = ht_1x2.get("D", 0.0) + ht_1x2.get("H", 0.0)

    # HT favorite wins AND FT favorite does not win (or reverse)
    htft_reverse = None
    if fav != "none" and htft_probs is not None:
        if fav == "home":
            # HT home win, FT not home win
            forward = htft_probs.get("HD", 0.0) + htft_probs.get("HA", 0.0)
            # HT not home win, FT home win
            reverse = (
                htft_probs.get("DH", 0.0)
                + htft_probs.get("AH", 0.0)
            )
            htft_reverse = forward + reverse
        else:
            forward = htft_probs.get("AD", 0.0) + htft_probs.get("AH", 0.0)
            reverse = htft_probs.get("DA", 0.0) + htft_probs.get("HA", 0.0)
            htft_reverse = forward + reverse

    return UpsetMetrics(
        favorite_side=fav,
        underdog_win=underdog_win,
        favorite_not_win=favorite_not_win,
        favorite_drop_points=favorite_not_win,
        handicap_upset=handicap_upset,
        ht_upset=ht_upset,
        htft_reverse=htft_reverse,
    )
