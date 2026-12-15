"""Match-day cutoff for poisson-dc-0.4.4. The 0.4.3 path still cuts on kickoff_at."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.application.import_service import ImportService
from app.application.predict import LEGACY_MODEL_VERSION, PredictMatch
from app.infrastructure import models as m


def _team(session: Session, league_id: int, key: str) -> m.Team:
    row = m.Team(league_id=league_id, external_key=key, name=key)
    session.add(row)
    session.flush()
    return row


def _played(
    session: Session,
    season_id: int,
    home: m.Team,
    away: m.Team,
    day: str,
    kickoff: str,
    hg: int,
    ag: int,
    key: str,
) -> m.Match:
    match = m.Match(
        season_id=season_id,
        external_match_key=key,
        kickoff_at=kickoff,
        match_date=day,
        home_team_id=home.id,
        away_team_id=away.id,
        handicap_line=0.0,
        data_tier="manual",
        data_status="ok",
    )
    session.add(match)
    session.flush()
    session.add(
        m.MatchResult(
            match_id=match.id,
            ft_home_goals=hg,
            ft_away_goals=ag,
            ht_home_goals=0,
            ht_away_goals=0,
            data_tier="manual",
            data_status="ok",
        )
    )
    return match


def test_same_day_earlier_kickoff_stays_out_of_day_window(session: Session) -> None:
    league = m.League(code="DAYCUT", name="Day Cut")
    session.add(league)
    session.flush()
    season = m.Season(league_id=league.id, name="2025-2026")
    session.add(season)
    session.flush()
    home = _team(session, league.id, "home")
    away = _team(session, league.id, "away")
    other = _team(session, league.id, "other")
    spare = _team(session, league.id, "spare")
    start = date(2025, 9, 1)
    for i in range(36):
        day = (start + timedelta(days=i)).isoformat()
        pair = ((home, away), (away, other), (home, spare), (other, spare))[i % 4]
        _played(
            session,
            season.id,
            pair[0],
            pair[1],
            day,
            f"{day}T12:00:00+00:00",
            1,
            0,
            f"hist-{i}",
        )
    _played(
        session,
        season.id,
        home,
        away,
        "2026-05-01",
        "2026-05-01T01:00:00+00:00",
        8,
        0,
        "same-day-early",
    )
    target = m.Match(
        season_id=season.id,
        external_match_key="target",
        kickoff_at="2026-05-01T20:00:00+00:00",
        match_date="2026-05-01",
        home_team_id=home.id,
        away_team_id=away.id,
        handicap_line=0.0,
        data_tier="manual",
        data_status="ok",
    )
    session.add(target)
    session.flush()

    legacy = PredictMatch(session, model_version=LEGACY_MODEL_VERSION).predict(target.id)
    current = PredictMatch(session).predict(target.id)
    assert legacy.model_version == "poisson-dc-0.4.3"
    assert legacy.feature_cutoff == "2026-05-01T20:00:00+00:00"
    assert legacy.probability_status == "OK"
    assert current.model_version == "poisson-dc-0.4.4"
    assert current.feature_cutoff == "2026-05-01"
    assert current.probability_status == "OK"
    assert current.lambda_home != legacy.lambda_home
    assert current.param_selection["cutoff"] == "match_date"
    assert "2^(-t/" in current.param_selection["lambda_reason"]


def test_backfill_uses_the_master_date_column(session: Session, tmp_path) -> None:
    league = m.League(code="BACKFILL", name="Backfill")
    session.add(league)
    session.flush()
    season = m.Season(league_id=league.id, name="2026")
    session.add(season)
    session.flush()
    home = _team(session, league.id, "h")
    away = _team(session, league.id, "a")
    match = m.Match(
        season_id=season.id,
        external_match_key="master-1",
        kickoff_at="2026-12-07T00:30:00+00:00",
        home_team_id=home.id,
        away_team_id=away.id,
        data_tier="manual",
        data_status="ok",
    )
    session.add(match)
    session.flush()
    master = tmp_path / "master.csv"
    master.write_text(
        "match_id,match_date,home_team,away_team\nmaster-1,2026-12-06,h,a\n",
        encoding="utf-8",
    )
    updated = ImportService(session).backfill_match_dates(str(master))
    assert updated == 1
    assert match.match_date == "2026-12-06"
