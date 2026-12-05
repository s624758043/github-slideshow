"""Generate deterministic SIMULATED fixtures (never real data).

Outputs:
  data/fixtures/tests/complete/history_extra/*  – extra DEMO-league history for tests
  data/imports/sandbox/demo_matchday/*          – self-contained sandbox matchday (all five plays)

Run: python3 scripts/generate_demo_fixtures.py
"""

from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta, timezone
from math import exp
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLLECTED = "2025-11-29T07:00:00Z"


def _poisson(rng: random.Random, lam: float) -> int:
    l_, k, p = exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l_:
            return k
        k += 1


def _round_robin(teams: list[str], start: datetime, rng: random.Random, prefix: str, league: str):
    strength = {t: 0.8 + 0.4 * rng.random() for t in teams}
    matches, results = [], []
    day = 0
    for home in teams:
        for away in teams:
            if home == away:
                continue
            ko = start + timedelta(days=day, hours=12)
            day += 1
            key = f"{prefix}_{home}_{away}"
            lh = 1.45 * strength[home] / strength[away]
            la = 1.10 * strength[away] / strength[home]
            ht_h, ht_a = _poisson(rng, lh * 0.45), _poisson(rng, la * 0.45)
            ft_h, ft_a = ht_h + _poisson(rng, lh * 0.55), ht_a + _poisson(rng, la * 0.55)
            matches.append(
                {
                    "external_match_key": key,
                    "jc_match_no": "",
                    "kickoff_at": ko.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "home_team_key": home,
                    "away_team_key": away,
                    "league_code": league,
                    "season_name": "2025",
                    "handicap_line": 0,
                    "source_name": "simulated:generator",
                    "source_url": "file://scripts/generate_demo_fixtures.py",
                    "collected_at": (ko + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "data_tier": "simulated",
                    "data_status": "ok",
                }
            )
            results.append(
                {
                    "external_match_key": key,
                    "ht_home_goals": ht_h,
                    "ht_away_goals": ht_a,
                    "ft_home_goals": ft_h,
                    "ft_away_goals": ft_a,
                    "source_name": "simulated:generator",
                    "collected_at": (ko + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "data_tier": "simulated",
                    "data_status": "ok",
                }
            )
    return matches, results


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def _odds(key: str, play: str, sel: str, odds: float, line=None) -> dict:
    return {
        "external_match_key": key,
        "market_type": "jc_sp",
        "play_type": play,
        "selection_key": sel,
        "odds_decimal": odds,
        "handicap_line": "" if line is None else line,
        "source_name": "simulated:generator",
        "collected_at": COLLECTED,
        "data_tier": "simulated",
        "data_status": "ok",
    }


def tests_history_extra() -> None:
    rng = random.Random(20251201)
    teams = [f"t{i}" for i in range(1, 9)]
    matches, results = _round_robin(
        teams, datetime(2025, 8, 15, tzinfo=timezone.utc), rng, "histx", "DEMO"
    )
    out = ROOT / "data" / "fixtures" / "tests" / "complete"
    for name, extra in (("matches.csv", matches), ("results.csv", results)):
        path = out / name
        with path.open(encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            fields = list(reader.fieldnames or [])
            base = [r for r in reader if not r["external_match_key"].startswith("histx_")]
        for col in extra[0]:
            if col not in fields:
                fields.append(col)
        rows = [{k: r.get(k, "") for k in fields} for r in base + extra]
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)


def sandbox_matchday() -> None:
    rng = random.Random(20251205)
    teams = ["北风", "南岸", "东城", "西港", "中山", "云海"]
    matches, results = _round_robin(
        teams, datetime(2025, 9, 1, tzinfo=timezone.utc), rng, "sbxh", "SBX"
    )
    fixtures = [
        ("sbx_md_001", "沙盒001", "北风", "南岸", -1),
        ("sbx_md_002", "沙盒002", "东城", "西港", -1),
        ("sbx_md_003", "沙盒003", "中山", "云海", 1),
    ]
    odds_rows: list[dict] = []
    for key, no, home, away, line in fixtures:
        matches.append(
            {
                "external_match_key": key,
                "jc_match_no": no,
                "kickoff_at": "2030-06-01T12:00:00Z",
                "home_team_key": home,
                "away_team_key": away,
                "league_code": "SBX",
                "season_name": "2025",
                "handicap_line": line,
                "source_name": "simulated:generator",
                "source_url": "file://scripts/generate_demo_fixtures.py",
                "collected_at": COLLECTED,
                "data_tier": "simulated",
                "data_status": "ok",
            }
        )
        h, d, a = (round(1.6 + rng.random(), 2), round(3.1 + rng.random(), 2), round(2.6 + rng.random() * 2, 2))
        odds_rows += [_odds(key, "1x2", "H", h), _odds(key, "1x2", "D", d), _odds(key, "1x2", "A", a)]
        odds_rows += [
            _odds(key, "handicap", "H", round(2.8 + rng.random(), 2), line),
            _odds(key, "handicap", "D", round(3.4 + rng.random(), 2), line),
            _odds(key, "handicap", "A", round(1.7 + rng.random(), 2), line),
        ]
        for g, base in zip(["0", "1", "2", "3", "4", "5", "6", "7+"], [9, 4.3, 3.3, 3.6, 5.5, 9.5, 17, 24]):
            odds_rows.append(_odds(key, "total_goals", g, round(base * (0.9 + 0.2 * rng.random()), 2)))
        for s, base in [("1-0", 7.5), ("2-0", 9.0), ("2-1", 8.0), ("1-1", 6.2), ("0-0", 10.0), ("0-1", 11.0), ("1-2", 13.0), ("H_OTHER", 30.0), ("D_OTHER", 120.0), ("A_OTHER", 60.0)]:
            odds_rows.append(_odds(key, "correct_score", s, round(base * (0.9 + 0.2 * rng.random()), 2)))
        for hf, base in [("HH", 3.4), ("HD", 15.0), ("HA", 30.0), ("DH", 5.0), ("DD", 5.2), ("DA", 9.0), ("AH", 28.0), ("AD", 15.0), ("AA", 7.5)]:
            odds_rows.append(_odds(key, "htft", hf, round(base * (0.9 + 0.2 * rng.random()), 2)))
    for row in matches:
        row["fixture_ref"] = "simulated:generator" if row["jc_match_no"] else ""
        row["fixture_verify_status"] = "VERIFIED_SCREENSHOT" if row["jc_match_no"] else ""
        row["home_team_name"] = row["home_team_key"]
        row["away_team_name"] = row["away_team_key"]
    standings = [
        {
            "league_code": "SBX",
            "season_name": "2025",
            "team_key": t,
            "as_of": "2025-12-05T00:00:00Z",
            "played": 10,
            "points": 10 + i,
            "goal_diff": i - 3,
            "rank": 6 - i,
            "source_name": "simulated:generator",
            "collected_at": COLLECTED,
            "data_tier": "simulated",
            "data_status": "ok",
        }
        for i, t in enumerate(teams)
    ]
    injuries = [
        {
            "team_key": t,
            "player_name": "NO_INJURY",
            "status": "none",
            "confirm_state": "confirmed",
            "external_match_key": "",
            "none_confirmed": "true",
            "source_name": "simulated:generator",
            "source_url": "file://scripts/generate_demo_fixtures.py",
            "collected_at": COLLECTED,
            "data_tier": "simulated",
            "data_status": "ok",
        }
        for t in teams
    ]
    out = ROOT / "data" / "imports" / "sandbox" / "demo_matchday"
    _write(out / "matches.csv", matches)
    _write(out / "results.csv", results)
    _write(out / "odds_jc_sp.csv", odds_rows)
    _write(out / "standings.csv", standings)
    _write(out / "injuries.csv", injuries)


if __name__ == "__main__":
    tests_history_extra()
    sandbox_matchday()
    print("ok")
