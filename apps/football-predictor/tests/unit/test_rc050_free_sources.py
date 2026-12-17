import pytest

from app.application import rc050_free_sources as sources
from tests.unit.test_rc050_source_evidence import _card


def test_openfootball_keeps_blank_scores_empty_and_has_no_invented_id():
    text = """= English Premier League 2024/25
▪ Matchday 1
Fri Aug 16 2024
  20:00 Manchester United FC v Fulham FC 1-0 (0-0)
Sat Aug 17
  15:00 Arsenal FC v Wolverhampton Wanderers FC
"""
    rows = sources.parse_openfootball(text, source_url="https://example.invalid/epl.txt")
    assert rows[0]["ft_home"] == 1 and rows[0]["ht_home"] == 0
    assert rows[1]["ft_home"] is None and rows[1]["ht_home"] is None
    assert rows[0]["source_match_id"] is None
    assert all(row["qualification"] == "candidate" and row["formal_source"] is False for row in rows)
    assert rows[1]["kickoff_date"] == "2024-08-17"


def test_openligadb_zero_is_real_but_missing_half_is_not_zero():
    payload = [{
        "matchID": 7, "leagueShortcut": "bl1", "leagueSeason": "2024",
        "matchDateTimeUTC": "2024-08-23T18:30:00Z", "lastUpdateDateTime": "2024-08-24T11:29:10",
        "team1": {"teamName": "Home"}, "team2": {"teamName": "Away"},
        "matchResults": [{"resultTypeKind": "After90Minutes", "pointsTeam1": 0, "pointsTeam2": 1}],
    }]
    (row,) = sources.parse_openligadb(payload, source_url="https://api.openligadb.de/getmatchdata/bl1/2024/1")
    assert row["ft_home"] == 0 and row["ht_home"] is None
    assert row["source_match_id"] == "7"
    assert row["completed_at"] is None and row["result_first_available_at"] is None


def test_open_matchday_blank_half_stays_blank():
    text = "gw,date,time,home,away,ft_home,ft_away,ft_result,ht_home,ht_away,ht_result,source\n1,2026-02-06,14:00,A,B,1,0,H,,,,espn\n"
    (row,) = sources.parse_open_matchday(text, source_url="https://example.invalid/j1.csv",
                                        league_id="j1", country="JP", season_id="2026")
    assert row["ft_home"] == 1 and row["ht_home"] is None and row["timezone"] is None


def test_sources_are_not_merged_by_name():
    english = sources.parse_openfootball("= English Premier League 2024/25\nFri Aug 16 2024\n  20:00 A v B 1-0 (0-0)\n",
                                        source_url="of")
    other = sources.parse_open_matchday(
        "gw,date,time,home,away,ft_home,ft_away,ft_result,ht_home,ht_away,ht_result,source\n1,2024-08-16,20:00,A,B,9,9,H,1,1,H,x\n",
        source_url="om", league_id="premier-league", country="GB-ENG", season_id="2024-25")
    report = sources.compare({"openfootball": english, "open_matchday": other})
    assert report["score_agreement_rate"] is None
    assert report["cross_source_id_match_rate"] == 0.0
    assert {row["source_name"] for row in report["by_source"]} == {"openfootball", "open_matchday"}


def test_jleague_adapter_parses_supplied_card_without_network(monkeypatch):
    monkeypatch.setattr("app.application.rc050_jleague_cards.fetch_card", lambda *_: pytest.fail("network"))
    row = sources.parse_jleague_official(_card(), url="https://data.j-league.or.jp/SFMS02/?match_card_id=900000001")
    assert row["source_match_id"] == "900000001"
    assert row["qualification"] == "candidate" and row["formal_source"] is False
    assert row["completed_at"] is None


def test_duplicate_and_conflict_counts():
    rows = sources.parse_openligadb([
        {"matchID": 1, "leagueShortcut": "bl1", "leagueSeason": "2024", "matchDateTimeUTC": "2024-08-23T18:30:00Z",
         "team1": {"teamName": "A"}, "team2": {"teamName": "B"},
         "matchResults": [{"resultTypeKind": "After90Minutes", "pointsTeam1": 1, "pointsTeam2": 0}]},
        {"matchID": 1, "leagueShortcut": "bl1", "leagueSeason": "2024", "matchDateTimeUTC": "2024-08-23T18:30:00Z",
         "team1": {"teamName": "A"}, "team2": {"teamName": "B"},
         "matchResults": [{"resultTypeKind": "After90Minutes", "pointsTeam1": 2, "pointsTeam2": 0}]},
    ], source_url="x")
    (report,) = sources.quality(rows)
    assert report["duplicate_matches"] == 1
    assert report["source_identity_conflicts"] == 1
    assert report["missing_match_id"] == 0
