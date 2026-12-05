"""SP pack merge rejects team conflicts and unknown match numbers."""

from __future__ import annotations

import csv
from pathlib import Path

from app.application.sp_pack_import import SpLeg, merge_sp_pack, teams_match


def test_teams_match_alias() -> None:
    assert teams_match("弗洛西诺内", "国际米兰", "弗洛西诺", "国际米兰")
    assert not teams_match("佛罗伦萨", "国际米兰", "弗洛西诺", "国际米兰")


def test_merge_rejects_conflict_and_extra(tmp_path: Path) -> None:
    bundle = tmp_path / "jc_x"
    (bundle / "source").mkdir(parents=True)
    with (bundle / "source" / "fixtures.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "issue",
                "jc_match_no",
                "league_code",
                "kickoff_beijing",
                "home_team_key",
                "away_team_key",
                "home_cn",
                "away_cn",
                "fixture_verify_status",
                "fixture_ref",
            ],
        )
        w.writeheader()
        w.writerow(
            {
                "issue": "x",
                "jc_match_no": "周六001",
                "league_code": "J1",
                "kickoff_beijing": "2026-12-05 13:00",
                "home_team_key": "A",
                "away_team_key": "B",
                "home_cn": "浦和红钻",
                "away_cn": "名古屋鲸",
                "fixture_verify_status": "VERIFIED_SCREENSHOT",
                "fixture_ref": "shot",
            }
        )
    with (bundle / "odds_jc_sp.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "external_match_key",
                "market_type",
                "play_type",
                "selection_key",
                "odds_decimal",
                "handicap_line",
                "source_name",
                "collected_at",
                "data_tier",
                "data_status",
            ],
        )
        w.writeheader()

    legs = [
        SpLeg("周六001", "浦和红钻", "名古屋鲸", "total_goals", "2", 3.5),
        SpLeg("周六001", "错误主队", "名古屋鲸", "total_goals", "3", 4.0),
        SpLeg("周六099", "幽灵", "球队", "total_goals", "1", 5.0),
    ]
    report = merge_sp_pack(bundle=bundle, legs=legs)
    assert report.imported == ["周六001"]
    assert report.odds_rows_added == 1
    assert report.rejected_conflict
    assert report.extras_not_in_bundle
    rows = list(csv.DictReader((bundle / "odds_jc_sp.csv").open(encoding="utf-8")))
    assert len(rows) == 1
    assert rows[0]["selection_key"] == "2"
