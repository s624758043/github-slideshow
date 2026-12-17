"""Build the committed golden bundle from the synthetic case.

The case is invented. It is not a row from the master table. Run from
``apps/football-predictor`` so ``app`` imports resolve, or let the unit test
load this file by path.
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.domain.probability_api import (  # noqa: E402
    HistoricalMatch,
    MatchSpec,
    predict,
    structural_elo_probs,
)

TEAMS = [f"Side{i}" for i in range(8)]
INPUT_PATH = ROOT / "tests" / "fixtures" / "v050_golden_input.json"
OUTPUT_PATH = ROOT / "tests" / "fixtures" / "v050_golden_output.json"


def build_case() -> tuple[MatchSpec, list[HistoricalMatch]]:
    start = date(2024, 8, 1)
    rows: list[HistoricalMatch] = []
    for i in range(40):
        rows.append(
            HistoricalMatch(
                match_id=f"h{i:02d}",
                match_date=(start + timedelta(days=i)).isoformat(),
                league_id="LG-1",
                league="Synthetic League",
                country="Freedonia",
                season="2024-2025",
                home_team=TEAMS[i % 8],
                away_team=TEAMS[(i + 3) % 8],
                ft_home=2 + (i % 4),
                ft_away=i % 3,
                ht_home=1,
                ht_away=0 if i % 3 == 0 else 1,
            )
        )
    rows.append(
        HistoricalMatch(
            match_id="same-day",
            match_date="2024-09-20",
            league_id="LG-1",
            league="Synthetic League",
            country="Freedonia",
            season="2024-2025",
            home_team="Side0",
            away_team="Side1",
            ft_home=9,
            ft_away=0,
            ht_home=4,
            ht_away=0,
            kickoff_at="2024-09-20T12:00:00+00:00",
            # 15:05 is a real finish stamp: not kickoff, not kickoff+90, not kickoff+120.
            completed_at="2024-09-20T15:05:00+00:00",
        )
    )
    rows.append(
        HistoricalMatch(
            match_id="other-country-same-id",
            match_date="2024-09-10",
            league_id="LG-1",
            league="Synthetic League",
            country="Otherland",
            season="2024-2025",
            home_team="Side0",
            away_team="Side2",
            ft_home=4,
            ft_away=0,
            ht_home=2,
            ht_away=0,
        )
    )
    rows.append(
        HistoricalMatch(
            match_id="other-league",
            match_date="2024-09-01",
            league_id="LG-OTHER",
            league="Synthetic League",
            country="Freedonia",
            season="2024-2025",
            home_team="Side0",
            away_team="Side1",
            ft_home=8,
            ft_away=8,
            ht_home=4,
            ht_away=4,
        )
    )
    match = MatchSpec(
        match_id="fixture",
        match_date="2024-09-20",
        kickoff_at="2024-09-20T18:00:00+00:00",
        league_id="LG-1",
        league="Synthetic League",
        country="Freedonia",
        season="2024-2025",
        home_team="Side0",
        away_team="Side1",
        handicap_line=-1.0,
    )
    return match, rows


def adjunct_elo(rows: list[HistoricalMatch]) -> dict:
    """Structural Elo on earlier LG-1 rows only. Not a PredictMatch output."""
    earlier = [row for row in rows if row.league_id == "LG-1" and row.match_date < "2024-09-20"]
    earlier.sort(key=lambda row: (row.match_date, row.match_id))
    rating = {name: 1500.0 for name in TEAMS}
    seen = {name: 0 for name in TEAMS}
    for row in earlier:
        home = rating[row.home_team]
        away = rating[row.away_team]
        expected = 1.0 / (1.0 + 10 ** (-((home + 60.0) - away) / 400.0))
        if row.ft_home > row.ft_away:
            score = 1.0
        elif row.ft_home == row.ft_away:
            score = 0.5
        else:
            score = 0.0
        rating[row.home_team] = home + 20.0 * (score - expected)
        rating[row.away_team] = away + 20.0 * ((1.0 - score) - (1.0 - expected))
        seen[row.home_team] += 1
        seen[row.away_team] += 1
    draws = sum(1 for row in earlier if row.ft_home == row.ft_away)
    base = draws / len(earlier)
    base = min(0.40, max(0.15, base))
    return {
        "source": "structural replay copied from elo_model.raw_probs; PredictMatch does not emit this",
        "rating_home": rating["Side0"] if seen["Side0"] else None,
        "rating_away": rating["Side1"] if seen["Side1"] else None,
        "draw_base": base,
        "probs": structural_elo_probs(rating["Side0"], rating["Side1"], draw_base=base),
    }


def main() -> None:
    match, rows = build_case()
    bundle = predict(match, rows)
    payload = {
        "input_note": "Synthetic teams and scores. Not copied from matches_master.csv.",
        "predict": bundle.as_dict(),
        "adjunct_not_from_service": {"elo": adjunct_elo(rows)},
    }
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
