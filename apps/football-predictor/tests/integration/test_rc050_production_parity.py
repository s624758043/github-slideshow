"""Compare RC math with the real production predictor on the same admitted results."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app.application.predict import PredictMatch
from app.application.rc050_model import calculate
from app.infrastructure import models as m


def test_rc050_matches_production_on_identical_admitted_history(session: Session) -> None:
    league = m.League(code="E0", name="Premier League")
    season_names = [f"{year}-{year + 1}" for year in range(2022, 2026)]
    seasons = {name: m.Season(league=league, name=name) for name in season_names}
    home, away, other, spare = [m.Team(league=league, name=name) for name in "ABCD"]
    session.add_all([league, *seasons.values(), home, away, other, spare])
    session.flush()

    def fixture_fields(season, home_team, away_team, kickoff):
        return {
            "country": "England",
            "league_id": league.code,
            "season_id": season,
            "home_team_id": str(home_team.id),
            "away_team_id": str(away_team.id),
            "match_date": kickoff.date().isoformat(),
            "kickoff_at": kickoff.isoformat(),
        }

    def insert_match(fields, key):
        match = m.Match(
            season_id=seasons[fields["season_id"]].id,
            external_match_key=key,
            home_team_id=int(fields["home_team_id"]),
            away_team_id=int(fields["away_team_id"]),
            match_date=fields["match_date"],
            kickoff_at=fields["kickoff_at"],
        )
        session.add(match)
        session.flush()
        return match

    target_kickoff = datetime(2026, 3, 1, 16, tzinfo=timezone.utc)
    fixture = fixture_fields(season_names[-1], home, away, target_kickoff)
    target = insert_match(fixture, "target")
    admitted_history = []

    # S1's scorelines affect league admission and the HT goal share, but the
    # production three-season strength window must only use S2–S4.
    opening_scores = [(0, 6, 0, 4), (1, 3, 0, 1), (3, 1, 1, 0), (4, 0, 2, 0)]
    for year, season, opening_score in zip(range(2022, 2026), season_names, opening_scores):
        first_kickoff = datetime(year, 10, 1, 14, tzinfo=timezone.utc)
        games = [
            (home, away, opening_score),
            (other, home, (2, 1, 1, 0)),
            (away, spare, (2, 0, 1, 0)),
            (other, spare, (1, 1, 0, 1)),
            (spare, home, (2, 2, 0, 1)),
            (away, other, (1, 3, 0, 1)),
            (home, other, (0, 1, 0, 0)),
            (spare, away, (0, 2, 0, 1)),
        ]
        for i, (host, visitor, (ft_home, ft_away, ht_home, ht_away)) in enumerate(games):
            kickoff = first_kickoff + timedelta(weeks=i)
            completed = kickoff + timedelta(hours=2)
            available = completed + timedelta(minutes=5)
            collected = available + timedelta(hours=1)
            assert kickoff.date() < target_kickoff.date()
            assert max(completed, available, collected) < target_kickoff

            key = f"history-{year}-{i}"
            fields = fixture_fields(season, host, visitor, kickoff)
            row = {
                **fields,
                "source_name": "parity-fixture",
                "source_match_id": key,
                "completed_at": completed.isoformat(),
                "available_at": available.isoformat(),
                "collected_at": collected.isoformat(),
                "ft_home": ft_home,
                "ft_away": ft_away,
                "ht_home": ht_home,
                "ht_away": ht_away,
            }
            admitted_history.append(row)
            match = insert_match(fields, key)
            session.add(
                m.MatchResult(
                    match_id=match.id,
                    ft_home_goals=row["ft_home"],
                    ft_away_goals=row["ft_away"],
                    ht_home_goals=row["ht_home"],
                    ht_away_goals=row["ht_away"],
                    source_name=row["source_name"],
                    collected_at=row["collected_at"],
                    data_tier="manual",
                    data_status="ok",
                )
            )

    session.flush()
    assert session.get(m.MatchResult, target.id) is None

    production = PredictMatch(session).predict(target.id)
    assert production.model_version == "poisson-dc-0.4.4"
    assert production.feature_cutoff == fixture["match_date"]
    assert production.probability_status == production.htft_status == "OK"
    assert production.param_selection["lambda_source"] == "own_model"
    assert production.param_selection["n_matches"] == len(admitted_history) == 32
    assert production.home_sample_size == production.away_sample_size == 12
    assert production.param_selection["ht_samples"] == 32
    assert production.param_selection["alpha_ht"] == pytest.approx(32 / 90)

    baseline = calculate(fixture, admitted_history)
    assert baseline["lambdas"] == pytest.approx(
        {"home": production.lambda_home, "away": production.lambda_away},
        rel=1e-12,
        abs=1e-12,
    )
    assert set(production.one_x_two) == {"H", "D", "A"}
    assert baseline["dc"] == pytest.approx(production.one_x_two, rel=1e-12, abs=1e-12)
    assert set(production.htft) == {ht + ft for ht in "HDA" for ft in "HDA"}
    assert baseline["htft"]["single_alpha"] == pytest.approx(
        production.htft, rel=1e-12, abs=1e-12
    )
