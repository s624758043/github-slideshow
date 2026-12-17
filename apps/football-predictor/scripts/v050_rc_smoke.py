"""End-to-end synthetic smoke: local files -> CLI -> immutable ledger -> evaluation."""

import csv
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from app.application.rc050_inputs import IDENTITY, MATCH_CONTEXT, digest

RUNNER = Path(__file__).with_name("v050_rc.py")
SOURCE = "synthetic_rc050_smoke"
LOCK = "2026-12-17T10:00:00+08:00"
ISSUE = "2026-12-18T10:00:00+08:00"
POST = "2026-12-18T18:00:00+08:00"


def fixture(league, match_id, kickoff):
    return {
        "country": "SYNTHETIC", "league_id": league, "season_id": "S2026",
        "source_name": SOURCE, "source_match_id": match_id,
        "home_team_id": "team-01", "away_team_id": "team-02",
        "match_date": kickoff.date().isoformat(), "match_timezone": "Asia/Shanghai",
        "kickoff_at": kickoff.isoformat(), "status": "SCHEDULED",
    }


def result(match, ft, ht):
    finished = datetime.fromisoformat(match["kickoff_at"]) + timedelta(hours=2)
    return {**match, "status": "FINAL_90", "completed_at": finished.isoformat(),
            "available_at": (finished + timedelta(minutes=5)).isoformat(),
            "ft_home": ft[0], "ft_away": ft[1], "ht_home": ht[0], "ht_away": ht[1]}


def bundle(root, tag, kind, rows, capture, *, source=SOURCE, mode="synthetic", url=None,
           capture_method=None):
    raw = root / (tag + "-raw.json")
    raw.write_text(json.dumps({"origin": "SYNTHETIC TEST BYTES, NOT AN OFFICIAL CAPTURE", "rows": rows}))
    source_sha = digest(raw.read_bytes())
    table = root / (tag + ".csv")
    cols = [*IDENTITY, *MATCH_CONTEXT, "source_sha256", "status"]
    if kind == "results":
        cols += ["available_at", "completed_at", "ft_home", "ft_away", "ht_home", "ht_away"]
    with table.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, cols)
        writer.writeheader()
        writer.writerows({**row, "source_sha256": source_sha} for row in rows)
    manifest = root / (tag + ".json")
    manifest.write_text(json.dumps({
        "schema": "rc050-local-v1", "kind": kind, "mode": mode,
        "table": {"file": table.name, "sha256": digest(table.read_bytes())},
        "artifacts": [{"file": raw.name, "sha256": source_sha, "source_name": source,
                       "source_url": url or "fixture:synthetic", "collected_at": capture,
                       "capture_method": capture_method}],
    }), encoding="utf-8")
    return manifest


def smoke(root):
    lock, issue = map(datetime.fromisoformat, (LOCK, ISSUE))
    targets = [fixture(league, tag, issue + timedelta(hours=offset))
               for league, tag, offset in (("L1", "A", 2), ("L1", "B", 3), ("L2", "C", 4),
                                           ("L1", "already-started", -1))]
    fixtures = bundle(root, "fixture-batch", "fixtures", targets, lock.isoformat())
    history = [
        result(fixture(league, f"{i:04}", issue - timedelta(days=i + 1)),
               ((i % 3) + 1, i % 2), (i % 2, 0) if league == "L1" else (None, None))
        for i in range(32) for league in ("L1", "L2")
    ]
    past = bundle(root, "history-batch", "results", history, (issue - timedelta(hours=1)).isoformat())
    scores = [result(match, (2, 1), (None, None) if match["source_match_id"] == "B" else (1, 0))
              for match in targets]
    actuals = bundle(root, "result-batch", "results", scores, POST)
    db = root / "rc050-smoke.sqlite3"

    def call(command, at, *extra, enabled=True):
        run = subprocess.run(
            [sys.executable, str(RUNNER), command, "--db", str(db), "--synthetic-at", at,
             *map(str, extra)], check=True, capture_output=True, text=True,
            env={**os.environ, "FOOTBALL_RC050_ENABLED": "1" if enabled else "0"},
        )
        return json.loads(run.stdout)

    disabled = call("collect", ISSUE, "--fixtures", fixtures, "--history", past, enabled=False)
    assert disabled["status"] == "DISABLED" and not db.exists()
    call("init", LOCK, "--mode", "synthetic")
    first = call("collect", ISSUE, "--fixtures", fixtures, "--history", past)
    replay = call("collect", ISSUE, "--fixtures", fixtures, "--history", past)
    settlement = call("settle", POST, "--actuals", actuals)
    repeated = call("settle", POST, "--actuals", actuals)
    verified = call("verify-run", POST)
    report = call("evaluate", POST)
    assert [r["status"] for r in first["results"]].count("FROZEN") == 3
    assert [r["status"] for r in first["results"]].count("MISSED_PREMATCH_NO_BACKFILL") == 1
    assert [r["status"] for r in replay["results"]].count("ALREADY_FROZEN") == 3
    assert [r["status"] for r in settlement["results"]].count("SETTLED") == 3
    assert [r["status"] for r in repeated["results"]].count("ALREADY_SETTLED") == 3
    assert verified == {"mode": "synthetic", "forecasts_verified": 3}
    assert report["hda"]["overall"]["n"] == 3 and report["htft"]["n"] == 1
    assert not report["formal_readiness"]["qualifies"]
    return {"label": "SYNTHETIC — NOT FORMAL SAMPLES", "formal_sample_count": 0,
            "history_rows": len(history), "first": first, "repeat": replay, "settle": settlement,
            "verify": verified, "coverage": report["coverage"]["overall"],
            "hda_same_matches": report["hda"]["overall"]["n"], "htft_same_matches": report["htft"]["n"]}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="rc050-synthetic-") as directory:
        print(json.dumps(smoke(Path(directory)), ensure_ascii=False, indent=2))
