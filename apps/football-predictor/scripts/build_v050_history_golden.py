"""Freeze real pre-match slices from commit 58dc23b and the old report.

Side0..Side7 stay in ``v050_golden_output.json`` and are synthetic.
This file does not write match rows. It writes parameters, the master hash,
prediction numbers, and the command.

The old service numbers come from the domain modules at 58dc23b, loaded from
``--old-backend``. The old report numbers come from ``internal/jc20261216_v044.py``
with that same backend already imported. The current block is
``probability_api.predict`` and is compared with those, not with itself.

Usage, from apps/football-predictor, after a worktree of 58dc23b:

  PYTHONNOUSERSITE=1 python3 scripts/build_v050_history_golden.py \\
    --old-backend /tmp/v044-main/apps/football-predictor/backend
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORE = Path("/cursor/stores/bc-3dc8f946-d45c-4e51-b014-41b848a980e7")
MASTER = STORE / "football-backtest-2025-2026/processed/matches_master.csv"
REPORT = STORE / "internal/jc20261216_v044.py"
ELO = STORE / "football-backtest-2025-2026/models"
OUTPUT = ROOT / "tests/fixtures/v050_history_golden.json"
OLD_COMMIT = "58dc23b89dde970eada230206dd874e23c19b6e5"
CHARTS = "FOOTBALL_CHARTS_V2026.10"

SLICES = (
    {
        "match_id": "1e5501dc37481c9ccf79",
        "kind": "league-half-time",
        "country": "England",
        "league": "Premier League",
    },
    {
        "match_id": "f37e932be4b01f6584ba",
        "kind": "league-half-time",
        "country": "Japan",
        "league": "J1 League",
    },
    {
        "match_id": "01e19e6368f620833082",
        "kind": "league-half-time",
        "country": "Italy",
        "league": "Serie A",
    },
    {
        "match_id": "c75bf5ddb46043dd8897",
        "kind": "cup-no-history",
        "country": "",
        "league": "FIFA Intercontinental Cup",
    },
)


def master_sha() -> str:
    digest = hashlib.sha256()
    with MASTER.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_raw():
    import csv

    with MASTER.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def completed(row) -> bool:
    return (
        row.get("match_status") == "completed"
        and (row.get("ft_home_goals") or "").strip() != ""
        and (row.get("ft_away_goals") or "").strip() != ""
    )


def gap_days(earlier: str, later: str) -> int:
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def service_rows(raw, country: str, league: str, match_date: str):
    rows = []
    for row in raw:
        if not completed(row):
            continue
        if row.get("coverage_status") == CHARTS:
            continue
        if (row.get("country") or "").strip() != country or row["league"].strip() != league:
            continue
        if row["match_date"] >= match_date:
            continue
        rows.append(row)
    rows.sort(key=lambda item: (item["match_date"], item["match_id"]))
    return rows


def ids_sha(rows) -> str:
    digest = hashlib.sha256()
    for row in rows:
        digest.update(row["match_id"].encode())
        digest.update(b"\n")
    return digest.hexdigest()


def old_service(raw) -> list[dict]:
    from app.domain.htft import independent_htft
    from app.domain.markets import handicap_three_way_probs, one_x_two_from_matrix, total_goals_probs
    from app.domain.poisson import build_dixon_coles_matrix
    from app.domain.strength import (
        DAY_DECAY_HALF_LIFE,
        SEASON_WINDOW,
        MatchSample,
        build_weighted_prekick_index,
        canonical_season_name,
        day_decay_weight,
        estimate_league_priors,
        expected_goals,
        open_seasons,
    )

    sys.path.insert(0, str(ELO))
    from elo_model import raw_probs, replay, structural_parameters

    out = []
    for spec in SLICES:
        fixture = next(row for row in raw if row["match_id"] == spec["match_id"])
        history = service_rows(raw, spec["country"], spec["league"], fixture["match_date"])
        league_id = f"{spec['country']}|{spec['league']}"
        starts = [
            (canonical_season_name(spec["league"], (row.get("season") or "").strip()), row["match_date"])
            for row in history
        ]
        window = set(open_seasons(starts, fixture["match_date"], SEASON_WINDOW)) if history else set()
        used = [
            row
            for row in history
            if canonical_season_name(spec["league"], (row.get("season") or "").strip()) in window
        ]
        weights = [day_decay_weight(gap_days(row["match_date"], fixture["match_date"]), DAY_DECAY_HALF_LIFE) for row in used]
        item = {
            "match_id": spec["match_id"],
            "source": "58dc23b domain functions: strength, poisson, markets, htft. Not probability_api.",
            "history_rows": len(history),
            "window_rows": len(used),
            "history_ids_sha256": ids_sha(used),
            "handicap_line": 0.0,
        }
        home_n = sum(1 for row in used if row["home_team"].strip() == fixture["home_team"].strip() or row["away_team"].strip() == fixture["home_team"].strip())
        away_n = sum(1 for row in used if row["home_team"].strip() == fixture["away_team"].strip() or row["away_team"].strip() == fixture["away_team"].strip())
        if len(used) < 30 or home_n < 3 or away_n < 3:
            item["probability_status"] = "NO_PROBABILITY"
            item["reason"] = "league < 30 or team < 3"
            out.append(item)
            continue
        priors = estimate_league_priors(
            [(int(float(row["ft_home_goals"])), int(float(row["ft_away_goals"]))) for row in used],
            weights,
        )

        def samples(team: str):
            picked = []
            picked_w = []
            for row, weight in zip(used, weights):
                ft_h = int(float(row["ft_home_goals"]))
                ft_a = int(float(row["ft_away_goals"]))
                if row["home_team"].strip() == team:
                    picked.append(MatchSample(ft_h, ft_a, "home", row["match_date"]))
                    picked_w.append(weight)
                elif row["away_team"].strip() == team:
                    picked.append(MatchSample(ft_a, ft_h, "away", row["match_date"]))
                    picked_w.append(weight)
            return picked, picked_w

        home_s, home_w = samples(fixture["home_team"].strip())
        away_s, away_w = samples(fixture["away_team"].strip())
        home_idx = build_weighted_prekick_index(fixture["home_team"].strip(), "home", home_s, home_w, league_mu=priors.mu, poisson_k=10.0)
        away_idx = build_weighted_prekick_index(fixture["away_team"].strip(), "away", away_s, away_w, league_mu=priors.mu, poisson_k=10.0)
        lh, la = expected_goals(home_idx, away_idx, league_home=priors.home_gpg, league_away=priors.away_gpg, attack_contrast=0.093)
        dc = build_dixon_coles_matrix(lh, la, rho=-0.05, max_goals=8, compute_max=20)
        poi = build_dixon_coles_matrix(lh, la, rho=0.0, max_goals=8, compute_max=20)
        dc_ox = one_x_two_from_matrix(dc)
        poi_ox = one_x_two_from_matrix(poi)
        ht_rows = [
            row for row in used
            if (row.get("ht_home_goals") or "").strip() != "" and (row.get("ht_away_goals") or "").strip() != ""
        ]
        htft = None
        alpha = None
        if len(ht_rows) >= 30:
            sum_ht = sum(int(float(row["ht_home_goals"])) + int(float(row["ht_away_goals"])) for row in ht_rows)
            sum_ft = sum(int(float(row["ft_home_goals"])) + int(float(row["ft_away_goals"])) for row in ht_rows)
            if sum_ft > 0:
                alpha = min(0.60, max(0.30, sum_ht / sum_ft))
                model = independent_htft(lh, la, rho=-0.05, alpha_ht=alpha)
                htft = {key: float(model.probs[key]) for key in model.probs}
        elo_rows = [
            {
                "match_id": row["match_id"],
                "match_date": row["match_date"],
                "home_team": row["home_team"].strip(),
                "away_team": row["away_team"].strip(),
                "ft_home": int(float(row["ft_home_goals"])),
                "ft_away": int(float(row["ft_away_goals"])),
            }
            for row in used
        ]
        elo_rows.append({
            "match_id": f"target-{spec['match_id']}",
            "match_date": fixture["match_date"],
            "home_team": fixture["home_team"].strip(),
            "away_team": fixture["away_team"].strip(),
            "ft_home": 0,
            "ft_away": 0,
        })
        letters = [
            {"result": "H" if row["ft_home"] > row["ft_away"] else "A" if row["ft_home"] < row["ft_away"] else "D"}
            for row in elo_rows[:-1]
        ]
        params = structural_parameters(letters)
        stored = replay(elo_rows, params["k"], params["home_advantage"])
        elo_h, elo_a = stored[f"target-{spec['match_id']}"]
        elo = None
        if elo_h is not None and elo_a is not None:
            probs = raw_probs(elo_h, elo_a, params["home_advantage"], params["scale"], params["draw_base"], params["draw_slope"])
            elo = {"H": probs[0], "D": probs[1], "A": probs[2], "home_rating": elo_h, "away_rating": elo_a, "draw_base": params["draw_base"]}
        proxy = handicap_three_way_probs(dc, 0.0)
        item.update({
            "probability_status": "OK",
            "league_id_used": league_id,
            "lambda_home": float(lh),
            "lambda_away": float(la),
            "dixon_coles_1x2": {"H": float(dc_ox.home), "D": float(dc_ox.draw), "A": float(dc_ox.away)},
            "poisson_1x2": {"H": float(poi_ox.home), "D": float(poi_ox.draw), "A": float(poi_ox.away)},
            "dixon_coles_totals": {key: float(value) for key, value in total_goals_probs(dc).items()},
            "poisson_totals": {key: float(value) for key, value in total_goals_probs(poi).items()},
            "tail": float(dc.tail_prob),
            "poisson_tail": float(poi.tail_prob),
            "handicap_service": {key: float(proxy[key]) for key in "HDA"},
            "alpha": alpha,
            "htft": htft,
            "elo_1x2": None if elo is None else {key: elo[key] for key in "HDA"},
            "elo_home_rating": None if elo is None else elo["home_rating"],
            "elo_away_rating": None if elo is None else elo["away_rating"],
            "elo_source": "elo_model.py replay and raw_probs on the same 3-season rows. Not PredictMatch.",
        })
        out.append(item)
    return out


def current_predict(raw) -> list[dict]:
    from app.domain.probability_api import HistoricalMatch, MatchSpec, predict

    out = []
    for spec in SLICES:
        fixture = next(row for row in raw if row["match_id"] == spec["match_id"])
        history = service_rows(raw, spec["country"], spec["league"], fixture["match_date"])
        league_id = f"{spec['country']}|{spec['league']}"
        rows = []
        for row in history:
            ht_h = (row.get("ht_home_goals") or "").strip()
            ht_a = (row.get("ht_away_goals") or "").strip()
            rows.append(
                HistoricalMatch(
                    match_id=row["match_id"],
                    match_date=row["match_date"],
                    league_id=league_id,
                    league=spec["league"],
                    season=(row.get("season") or "").strip(),
                    home_team=row["home_team"].strip(),
                    away_team=row["away_team"].strip(),
                    country=spec["country"],
                    ft_home=int(float(row["ft_home_goals"])),
                    ft_away=int(float(row["ft_away_goals"])),
                    ht_home=int(float(ht_h)) if ht_h else None,
                    ht_away=int(float(ht_a)) if ht_a else None,
                )
            )
        match = MatchSpec(
            match_id=spec["match_id"],
            match_date=fixture["match_date"],
            league_id=league_id,
            league=spec["league"],
            season=(fixture.get("season") or "").strip(),
            home_team=fixture["home_team"].strip(),
            away_team=fixture["away_team"].strip(),
            country=spec["country"],
            handicap_line=0.0,
        )
        bundle = predict(match, rows).as_dict()
        keep = {
            "match_id": spec["match_id"],
            "source": "current probability_api.predict on the same non-chart rows",
            "probability_status": bundle["probability_status"],
            "lambda_home": bundle["lambda_home"],
            "lambda_away": bundle["lambda_away"],
            "dixon_coles_1x2": bundle["dixon_coles_1x2"],
            "poisson_1x2": bundle["poisson_1x2"],
            "dixon_coles_totals": bundle["dixon_coles_totals"],
            "poisson_totals": bundle["poisson_totals"],
            "tail": bundle["tail"],
            "poisson_tail": bundle["poisson_tail"],
            "handicap_service": bundle["handicap_service"],
            "handicap_full_grid": bundle["handicap_full_grid"],
            "alpha": bundle["alpha"],
            "htft": bundle["htft"],
            "elo_1x2": bundle["elo_1x2"],
            "elo_home_rating": bundle["elo_home_rating"],
            "elo_away_rating": bundle["elo_away_rating"],
            "history_n": len(bundle["history_used"]),
        }
        out.append(keep)
    return out


def old_report(raw) -> list[dict]:
    backend = Path(sys.argv[sys.argv.index("--old-backend") + 1]) if "--old-backend" in sys.argv else None
    if backend is None:
        raise RuntimeError("old report role needs --old-backend")
    sys.path.insert(0, str(backend))
    sys.path.insert(0, str(ELO))
    import app.domain.htft  # noqa: F401
    import app.domain.markets  # noqa: F401
    import app.domain.poisson  # noqa: F401
    import app.domain.settlement  # noqa: F401
    import app.domain.strength  # noqa: F401
    spec = importlib.util.spec_from_file_location("jc20261216_v044", REPORT)
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)
    scored = [report.as_match(row) for row in raw if report.completed(row)]
    scored.sort(key=lambda row: (row["match_date"], row["match_id"]))
    out = []
    for spec_row in SLICES:
        fixture = next(row for row in raw if row["match_id"] == spec_row["match_id"])
        report.CUTOFF = fixture["match_date"]
        if spec_row["country"] == "":
            named = [
                row for row in scored
                if row["league"] == spec_row["league"] and row["country"] == "" and row["match_date"] < fixture["match_date"]
            ]
            blank, notes, other_n = [], [], 0
        else:
            named, blank, notes, other_n = report.blank_merge(scored, spec_row["league"], spec_row["country"])
        history = sorted(named + blank, key=lambda row: (row["match_date"], row["match_id"]))
        kept = sum(1 for note in notes if note["kept"])
        base = {
            "match_id": spec_row["match_id"],
            "source": "jc20261216_v044.one_match with CUTOFF set to the fixture date. Includes charts and that file's blank-country merge. Not the service path.",
            "named_rows": len(named),
            "blank_rows_merged": len(blank),
            "blank_seasons_kept": kept,
            "other_country_rows": other_n,
        }
        if len(history) < 30:
            base["probability_status"] = "NO_PROBABILITY"
            base["reason"] = "report history < 30"
            out.append(base)
            continue
        try:
            pack = report.fit_league(history)
            priced = report.one_match(
                {
                    "code": spec_row["match_id"],
                    "home": fixture["home_team"].strip(),
                    "away": fixture["away_team"].strip(),
                    "league": spec_row["league"],
                    "country": spec_row["country"],
                    "line": 0.0,
                },
                pack,
                scored,
            )
        except Exception as exc:  # the old script raises when its own checks fail
            base["error"] = type(exc).__name__ + ": " + str(exc)[:300]
            out.append(base)
            continue
        if priced.get("short"):
            base["probability_status"] = "NO_PROBABILITY"
            base["reason"] = priced.get("reason")
            out.append(base)
            continue
        both = priced["both_venue_service"]
        dist = priced["dist"]
        base.update({
            "probability_status": "OK",
            "venue_split_lambda_home": priced["fitted"]["lambda_home"],
            "venue_split_lambda_away": priced["fitted"]["lambda_away"],
            "both_venue_lambda_home": both["lambda_home"],
            "both_venue_lambda_away": both["lambda_away"],
            "dixon_coles_1x2": dist["dc_1x2"],
            "poisson_1x2": dist["poisson_1x2"],
            "handicap_proxy_on_poisson": dist["handicap_proxy"],
            "elo_1x2": {key: priced["elo"][key] for key in "HDA"},
            "elo_home_rating": priced["elo"]["home_rating"],
            "elo_away_rating": priced["elo"]["away_rating"],
            "htft": None if priced["htft"] is None else priced["htft"]["probs"],
            "alpha": None if priced["htft"] is None else priced["htft"]["alpha"],
        })
        out.append(base)
    return out


def max_abs(left, right) -> float | None:
    if left is None or right is None:
        return None
    if isinstance(left, dict):
        return max(max_abs(left[key], right[key]) for key in left)
    return abs(float(left) - float(right))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("all", "old-service", "current", "old-report"), default="all")
    parser.add_argument("--old-backend", type=Path)
    args = parser.parse_args()
    raw = load_raw()
    if args.role == "old-service":
        json.dump(old_service(raw), sys.stdout)
        return
    if args.role == "current":
        json.dump(current_predict(raw), sys.stdout)
        return
    if args.role == "old-report":
        json.dump(old_report(raw), sys.stdout)
        return
    if args.old_backend is None:
        raise SystemExit("pass --old-backend pointing at the 58dc23b backend")
    env = {"PYTHONNOUSERSITE": "1", "PYTHONPATH": str(args.old_backend), "PATH": "/usr/bin:/bin"}
    old = json.loads(subprocess.check_output([sys.executable, __file__, "--role", "old-service"], env=env))
    report = json.loads(
        subprocess.check_output(
            [sys.executable, __file__, "--role", "old-report", "--old-backend", str(args.old_backend)],
            env={"PYTHONNOUSERSITE": "1", "PATH": "/usr/bin:/bin"},
        )
    )
    current = json.loads(
        subprocess.check_output(
            [sys.executable, __file__, "--role", "current"],
            env={"PYTHONNOUSERSITE": "1", "PYTHONPATH": str(ROOT / "backend"), "PATH": "/usr/bin:/bin"},
        )
    )
    by_id = {item["match_id"]: item for item in old}
    report_by = {item["match_id"]: item for item in report}
    slices = []
    for spec, got in zip(SLICES, current):
        previous = by_id[spec["match_id"]]
        fields = ("lambda_home", "lambda_away", "dixon_coles_1x2", "poisson_1x2", "tail", "htft", "elo_1x2", "elo_home_rating")
        gaps = {}
        for field in fields:
            if previous.get("probability_status") != "OK" or got.get("probability_status") != "OK":
                continue
            gaps[field] = max_abs(previous.get(field), got.get(field))
        fixture = next(row for row in raw if row["match_id"] == spec["match_id"])
        slices.append({
            "match_id": spec["match_id"],
            "kind": spec["kind"],
            "country": spec["country"],
            "league": spec["league"],
            "match_date": fixture["match_date"],
            "home_team": fixture["home_team"].strip(),
            "away_team": fixture["away_team"].strip(),
            "charts_excluded_from_service": True,
            "old_service": previous,
            "old_report": report_by[spec["match_id"]],
            "current": got,
            "current_minus_old_service": gaps,
        })
    payload = {
        "old_commit": OLD_COMMIT,
        "master_sha256": master_sha(),
        "master_note": "rows are not stored; regenerate with the command below in an environment that has this master",
        "command": "PYTHONNOUSERSITE=1 python3 scripts/build_v050_history_golden.py --old-backend /tmp/v044-main/apps/football-predictor/backend",
        "synthetic_side_teams": "tests/fixtures/v050_golden_output.json is synthetic and is not this baseline",
        "slices": slices,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT}")


if __name__ == "__main__":
    main()
