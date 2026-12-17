"""Ids shared by the walk-forward and the experiment interface.

``PredictMatch`` keeps the database integer ids. This module does not
assign an unknown country, league, season, or team to a named one.
"""

from __future__ import annotations

from app.domain.strength import canonical_season_name


def competition_key(country: str, league: str) -> tuple[str, str]:
    """Stripped country and league. An empty country stays empty."""
    return ((country or "").strip(), (league or "").strip())


def league_id(country: str, league: str) -> str:
    """Stable id. Two countries with the same league name do not share it."""
    country_text, league_text = competition_key(country, league)
    if league_text == "":
        raise ValueError("unknown league is not given an id")
    return f"{len(country_text)}:{country_text}/{league_text}"


def season_id(league: str, season: str) -> str:
    text = (season or "").strip()
    if text == "":
        raise ValueError("unknown season is not given an id")
    return canonical_season_name((league or "").strip(), text)


def team_id(name: str) -> str:
    text = (name or "").strip()
    if text == "":
        raise ValueError("unknown team is not given an id")
    return text
