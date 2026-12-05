"""Enriched match views for the UI layer."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import MarketType
from app.application.completeness import AssessCompleteness
from app.infrastructure import models as m


def _team_name(session: Session, team_id: int) -> str:
    t = session.get(m.Team, team_id)
    return t.name if t else str(team_id)


def _league_code(session: Session, season_id: Optional[int]) -> Optional[str]:
    if not season_id:
        return None
    season = session.get(m.Season, season_id)
    if not season or not season.league_id:
        return None
    league = session.get(m.League, season.league_id)
    return league.code if league else None


def jc_sp_odds_map(session: Session, match_id: int) -> dict[str, float]:
    rows = session.scalars(
        select(m.Odds).where(
            m.Odds.match_id == match_id,
            m.Odds.market_type == MarketType.JC_SP.value,
            m.Odds.play_type == "1x2",
        )
    ).all()
    return {r.selection_key: float(r.odds_decimal) for r in rows}


def list_matches_enriched(
    session: Session, *, include_simulated: bool = False, jc_only: bool = True
) -> list[dict[str, Any]]:
    q = select(m.Match).order_by(m.Match.kickoff_at)
    if jc_only:
        q = q.where(m.Match.jc_match_no.is_not(None), m.Match.jc_match_no != "")
    if not include_simulated:
        q = q.where(m.Match.data_tier != "simulated")
    out: list[dict[str, Any]] = []
    assessor = AssessCompleteness(session)
    for row in session.scalars(q).all():
        comp = assessor.assess(row.id)
        odds = jc_sp_odds_map(session, row.id)
        has_ext = (
            session.scalar(
                select(m.ExternalLambda.id).where(m.ExternalLambda.match_id == row.id).limit(1)
            )
            is not None
        )
        # Mirror PredictMatch research gate for list badges (incomplete / simulated / external λ).
        research_only = (not comp.passed) or row.data_tier == "simulated" or has_ext
        out.append(
            {
                "id": row.id,
                "external_match_key": row.external_match_key,
                "jc_match_no": row.jc_match_no,
                "kickoff_at": row.kickoff_at,
                "home_team": _team_name(session, row.home_team_id),
                "away_team": _team_name(session, row.away_team_id),
                "home_team_id": row.home_team_id,
                "away_team_id": row.away_team_id,
                "league_code": _league_code(session, row.season_id),
                "handicap_line": row.handicap_line,
                "data_tier": row.data_tier,
                "data_status": row.data_status,
                "source_name": row.source_name,
                "collected_at": row.collected_at,
                "odds_1x2": odds,
                "fixture_ref": row.fixture_ref,
                "fixture_verify_status": row.fixture_verify_status,
                "completeness_passed": comp.passed,
                "completeness_items": [i.__dict__ for i in comp.items],
                "research_only": research_only,
                "has_external_lambda": has_ext,
            }
        )
    return out


def match_detail(session: Session, match_id: int) -> Optional[dict[str, Any]]:
    row = session.get(m.Match, match_id)
    if row is None:
        return None
    comp = AssessCompleteness(session).assess(match_id)
    injuries = session.scalars(
        select(m.Injury).where(
            m.Injury.team_id.in_([row.home_team_id, row.away_team_id])
        )
    ).all()
    standings = session.scalars(
        select(m.StandingSnapshot).where(
            m.StandingSnapshot.team_id.in_([row.home_team_id, row.away_team_id])
        )
    ).all()
    odds = session.scalars(select(m.Odds).where(m.Odds.match_id == match_id)).all()
    return {
        "match": {
            "id": row.id,
            "external_match_key": row.external_match_key,
            "jc_match_no": row.jc_match_no,
            "kickoff_at": row.kickoff_at,
            "home_team": _team_name(session, row.home_team_id),
            "away_team": _team_name(session, row.away_team_id),
            "home_team_id": row.home_team_id,
            "away_team_id": row.away_team_id,
            "league_code": _league_code(session, row.season_id),
            "handicap_line": row.handicap_line,
            "data_tier": row.data_tier,
            "data_status": row.data_status,
            "source_name": row.source_name,
            "source_url": row.source_url,
            "collected_at": row.collected_at,
            "fixture_ref": row.fixture_ref,
            "fixture_verify_status": row.fixture_verify_status,
        },
        "completeness": comp.as_dict(),
        "injuries": [
            {
                "team_id": i.team_id,
                "player_name": i.player_name,
                "status": i.status,
                "confirm_state": i.confirm_state,
                "none_confirmed": bool(i.none_confirmed),
                "source_name": i.source_name,
                "collected_at": i.collected_at,
                "data_status": i.data_status,
            }
            for i in injuries
        ],
        "standings": [
            {
                "team_id": s.team_id,
                "as_of": s.as_of,
                "played": s.played,
                "points": s.points,
                "goal_diff": s.goal_diff,
                "rank": s.rank,
                "source_name": s.source_name,
                "collected_at": s.collected_at,
            }
            for s in standings
        ],
        "odds": [
            {
                "market_type": o.market_type,
                "play_type": o.play_type,
                "selection_key": o.selection_key,
                "odds_decimal": o.odds_decimal,
                "handicap_line": o.handicap_line,
                "source_name": o.source_name,
                "collected_at": o.collected_at,
                "data_tier": o.data_tier,
            }
            for o in odds
        ],
    }
