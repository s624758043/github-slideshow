"""End-to-end synthetic smoke: local files -> CLI -> immutable ledger -> evaluation."""

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from app.application import rc050_ledger
from app.application.rc050_inputs import IDENTITY, MATCH_CONTEXT, digest

RUNNER = Path(__file__).with_name("v050_rc.py")
SOURCE = "synthetic_rc050_smoke"
LABEL = "SYNTHETIC — NOT FORMAL SAMPLES"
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


def _runner(db):
    def call(command, at, *extra, enabled=True):
        run = subprocess.run(
            [sys.executable, str(RUNNER), command, "--db", str(db), "--synthetic-at", at,
             *map(str, extra)], capture_output=True, text=True,
            env={**os.environ, "FOOTBALL_RC050_ENABLED": "1" if enabled else "0"},
        )
        if run.returncode:
            raise AssertionError(f"{command} failed ({run.returncode}): {run.stderr.strip()}")
        return json.loads(run.stdout)

    return call


def _collecting(call, at, *, matches, leagues, months):
    observed = {"matches": matches, "leagues": leagues, "months": months}
    hidden = {"cohort_sha256", "hda", "htft", "interval_non_regression", "report",
              "coverage", "formal_readiness", "log_loss", "calibration", "paired"}
    status, evaluation = call("status", at), call("evaluate", at)
    for output in (status, evaluation):
        assert output["status"] == "COLLECTING", output
        assert output["observed"] == observed, output
        assert hidden.isdisjoint(output), output
    return status, evaluation


def _count_status(output, value):
    return sum(row["status"] == value for row in output["results"])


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
    call = _runner(db)
    disabled = call("collect", ISSUE, "--fixtures", fixtures, "--history", past, enabled=False)
    assert disabled["status"] == "DISABLED" and not db.exists()
    call("init", LOCK, "--mode", "synthetic")
    first = call("collect", ISSUE, "--fixtures", fixtures, "--history", past)
    replay = call("collect", ISSUE, "--fixtures", fixtures, "--history", past)
    settlement = call("settle", POST, "--actuals", actuals)
    repeated = call("settle", POST, "--actuals", actuals)
    verified = call("verify-run", POST)
    status, evaluation = _collecting(call, POST, matches=3, leagues=2, months=1)
    assert _count_status(first, "FROZEN") == 3
    assert _count_status(first, "MISSED_PREMATCH_NO_BACKFILL") == 1
    assert _count_status(replay, "ALREADY_FROZEN") == 3
    assert _count_status(settlement, "SETTLED") == 3
    assert _count_status(repeated, "ALREADY_SETTLED") == 3
    assert verified == {"mode": "synthetic", "forecasts_verified": 3}
    with rc050_ledger.ledger(db) as ledger:
        forecasts = rc050_ledger.objects(ledger, "predictions")
        labels = rc050_ledger.objects(ledger, "settlements")
    assert len(forecasts) == len(labels) == 3
    assert {row["key"] for row in forecasts} == {row["key"] for row in labels}
    score_fields = {"ft_home", "ft_away", "ht_home", "ht_away"}
    assert all(not score_fields & (row.keys() | row["fixture"].keys()) for row in forecasts)
    return {"label": LABEL, "formal_sample_count": 0,
            "history_rows": len(history), "first": first, "repeat": replay, "settle": settlement,
            "verify": verified, "coverage": status["observed"], "status": status, "evaluate": evaluation}


def _qualifying_day(root, tag, issue, leagues):
    post = (issue + timedelta(hours=8)).isoformat()
    targets = [
        fixture(leagues[i % len(leagues)], f"{tag}-{i:03}", issue + timedelta(hours=2, minutes=i // len(leagues)))
        for i in range(250)
    ]
    fixtures = bundle(root, f"{tag}-fixtures", "fixtures", targets, issue.isoformat())
    history = [
        result(fixture(league, f"{tag}-past-{i:02}", issue - timedelta(days=i + 1)),
               ((i % 3) + 1, i % 2), (1, 0) if league == leagues[0] else (None, None))
        for league in leagues for i in range(31)
    ]
    past = bundle(root, f"{tag}-history", "results", history, (issue - timedelta(minutes=5)).isoformat())
    scores = [result(match, (2, 1), (1, 0) if i == 0 else (None, None))
              for i, match in enumerate(targets)]
    return fixtures, past, scores, post


def qualifying_smoke(root):
    """Prove that a synthetic CLI ledger seals at its first qualifying settlement."""
    first_issue = datetime.fromisoformat(LOCK) + timedelta(days=1)
    # More than two months later, also beyond the old 56-day collection window.
    second_issue = first_issue + timedelta(weeks=9)
    leagues = [f"L{i}" for i in range(1, 9)]
    db = root / "rc050-qualifying.sqlite3"
    call = _runner(db)
    call("init", LOCK, "--mode", "synthetic")

    first_fixtures, first_history, first_scores, first_post = _qualifying_day(root, "day1", first_issue, leagues)
    first = call("collect", first_issue.isoformat(), "--fixtures", first_fixtures, "--history", first_history)
    assert _count_status(first, "FROZEN") == 250
    first_actuals = bundle(root, "day1-actuals", "results", first_scores, first_post)
    assert _count_status(call("settle", first_post, "--actuals", first_actuals), "SETTLED") == 250
    _collecting(call, first_post, matches=250, leagues=8, months=1)

    fixtures, history, scores, post = _qualifying_day(root, "day2", second_issue, leagues)
    second = call("collect", second_issue.isoformat(), "--fixtures", fixtures, "--history", history)
    assert _count_status(second, "FROZEN") == 250
    # The latest version changes the FT winner but is still the same unique match.
    correction = {**first_scores[0], "ft_home": 0, "ft_away": 2, "ht_home": 0,
                  "available_at": (datetime.fromisoformat(post) - timedelta(minutes=1)).isoformat()}
    mostly = bundle(root, "day2-first-249", "results", [*scores[:-1], correction], post)
    assert _count_status(call("settle", post, "--actuals", mostly), "SETTLED") == 250
    before_seal, before_evaluation = _collecting(call, post, matches=499, leagues=8, months=2)

    last = bundle(root, "day2-crossing", "results", scores[-1:], post)
    crossing = call("settle", post, "--actuals", last)
    assert crossing["status"] == "SEALED", crossing
    sealed = call("status", post)
    assert sealed["status"] == "SEALED", sealed
    assert sealed["observed"] == {"matches": 500, "leagues": 8, "months": 2}, sealed
    cohort_sha = sealed["cohort_sha256"]
    assert len(cohort_sha) == 64 and all(char in "0123456789abcdef" for char in cohort_sha)
    assert crossing["cohort_sha256"] == cohort_sha
    report = call("evaluate", post)
    assert report["cohort_sha256"] == cohort_sha and report["mode"] == "synthetic"
    assert report["hda"]["overall"]["n"] == 500 and report["htft"]["n"] == 2
    assert report["hda"]["overall"]["models"]["production_baseline"]["log_loss_by_actual"]["A"]["n"] == 1
    assert report["formal_readiness"]["sample_minimum_met"] and not report["formal_readiness"]["qualifies"]

    later = (datetime.fromisoformat(post) + timedelta(hours=1)).isoformat()
    next_match = fixture(leagues[0], "after-seal", second_issue + timedelta(hours=11))
    next_fixtures = bundle(root, "after-seal-fixtures", "fixtures", [next_match], post)
    new_version = {**first_scores[0], "available_at": later}
    revised = bundle(root, "after-seal-correction", "results", [new_version], later)
    sealed_bytes = digest(db.read_bytes())
    for outcome in (
        call("collect", later, "--fixtures", next_fixtures, "--history", history),
        call("settle", later, "--actuals", revised),
    ):
        assert outcome["status"] == "SEALED" and outcome["cohort_sha256"] == cohort_sha, outcome
    assert call("status", later) == sealed
    assert call("evaluate", later) == report
    assert digest(db.read_bytes()) == sealed_bytes

    return {"label": LABEL, "formal_sample_count": 0, "before_seal": before_seal,
            "before_evaluation": before_evaluation, "status": sealed, "coverage": sealed["observed"],
            "cohort_sha256": cohort_sha, "hda_same_matches": report["hda"]["overall"]["n"],
            "htft_same_matches": report["htft"]["n"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qualifying", "--seal", action="store_true",
                        help="exercise the full synthetic cohort seal with 500 matches")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="rc050-synthetic-") as directory:
        run = qualifying_smoke if args.qualifying else smoke
        print(json.dumps(run(Path(directory)), ensure_ascii=False, indent=2))
