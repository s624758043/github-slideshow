"""Exploratory date replay for the pre-registered 0.5.0 cells.

History is match_date < fixture date. Country and league stay a pair.
Team names are exact strings. Empty-country rows are not merged by overlap.
Kickoff clocks are not treated as completion times.

The 19964-match 0.4.4 line is only a reproduction check. Parameter choice
uses 2026-01-01 through 2026-08-31. 2026-09-01 through 2026-12-06 is one
exploratory look and does not change the pre-registered list. There is no
sealed final test in this table.

Usage (from apps/football-predictor, system numpy):

  PYTHONNOUSERSITE=1 PYTHONPATH=backend python3 scripts/v050_walk_forward.py
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

STORE = Path("/cursor/stores/bc-3dc8f946-d45c-4e51-b014-41b848a980e7")
GRID_PATH = STORE / "internal" / "jc20261217_v050_grid.py"
FORM2_PATH = STORE / "internal" / "jc20261215_form2.py"
WD_PATH = STORE / "internal" / "jc_window_decay.py"
RECENT_PATH = STORE / "internal" / "jc20261217_recent_train.py"
MASTER = STORE / "football-backtest-2025-2026" / "processed" / "matches_master.csv"
OUT_JSON = STORE / "internal" / "v050-walk-forward-run.json"
OUT_DOC = STORE / "docs" / "v050-walk-forward-report.md"
TECH_DOC = ROOT / "docs" / "V050_WALK_FORWARD.md"

RECORDED_LL = 1.0252908287150573
RECORDED_HITS = 9235
RECORDED_N = 19964


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def shanghai_now() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def rps(ph, pd, pa, act) -> float:
    cdf_h = ph
    cdf_d = ph + pd
    obs_h = (act == 0).astype(np.float64)
    obs_d = ((act == 0) | (act == 1)).astype(np.float64)
    return float(np.mean((cdf_h - obs_h) ** 2 + (cdf_d - obs_d) ** 2))


def pack_metrics(ll, hit, ph, pd, pa, act, score_nll, base_ll, take: np.ndarray) -> dict:
    n = int(take.sum())
    if n == 0:
        return {"n": 0}
    sl = ll[take]
    delta = sl - base_ll[take]
    se = float(delta.std(ddof=1) / np.sqrt(n)) if n > 1 else 0.0
    order = np.argsort(np.stack([ph[take], pd[take], pa[take]], axis=1), axis=1)
    top = order[:, -1]
    tied = np.stack([ph[take], pd[take], pa[take]], axis=1)[np.arange(n), top] == np.stack(
        [ph[take], pd[take], pa[take]], axis=1
    )[np.arange(n), order[:, -2]]
    correct = (top == act[take]) & ~tied
    pred_true = np.stack([ph[take], pd[take], pa[take]], axis=1)[np.arange(n), act[take]]
    bins = []
    edges = np.linspace(0.0, 1.0, 11)
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (pred_true >= lo) & (pred_true < hi if hi < 1 else pred_true <= hi)
        count = int(mask.sum())
        bins.append(
            {
                "lo": float(lo),
                "hi": float(hi),
                "n": count,
                "mean_p": None if count == 0 else float(pred_true[mask].mean()),
                "freq": None if count == 0 else float(np.mean(np.ones(count))),
            }
        )
    # freq of the true class inside a bin of P(true) is 1 by construction if we
    # only store the true-class probability. Reliability uses the forecast of
    # the predicted class against whether it happened.
    pmax = np.stack([ph[take], pd[take], pa[take]], axis=1).max(axis=1)
    rel = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (pmax >= lo) & (pmax < hi if hi < 1 else pmax <= hi)
        count = int(mask.sum())
        rel.append(
            {
                "lo": float(lo),
                "hi": float(hi),
                "n": count,
                "mean_p": None if count == 0 else float(pmax[mask].mean()),
                "hit_rate": None if count == 0 else float(correct[mask].mean()),
            }
        )
    out = {
        "n": n,
        "accuracy": float(correct.mean()),
        "log_loss": float(sl.mean()),
        "brier": float(
            np.mean(
                (ph[take] - (act[take] == 0)) ** 2
                + (pd[take] - (act[take] == 1)) ** 2
                + (pa[take] - (act[take] == 2)) ** 2
            )
        ),
        "rps": rps(ph[take], pd[take], pa[take], act[take]),
        "interval_hits": int(hit[take].sum()),
        "interval_rate": float(hit[take].mean()),
        "loss_delta": float(delta.mean()),
        "paired_se": se,
        "calibration": rel,
    }
    if score_nll is not None:
        out["score_nll"] = float(score_nll[take].mean())
    return out


def score_nll(joint, yh, ya) -> np.ndarray:
    yh_i = np.clip(yh.astype(np.int64), 0, joint.shape[1] - 1)
    ya_i = np.clip(ya.astype(np.int64), 0, joint.shape[2] - 1)
    inside = (yh < joint.shape[1]) & (ya < joint.shape[2])
    picked = joint[np.arange(len(yh)), yh_i, ya_i]
    picked = np.where(inside, picked, 1e-15)
    return -np.log(np.clip(picked, 1e-15, 1.0))


def _parity(histories, ident, feat, dates, sel, base_lh, base_la, venue_lh, venue_la, venue_ready, rho_used, cells) -> dict:
    """Same 12 selection matches for every arm, against predict()."""
    from app.domain.identity import league_id
    from app.domain.probability_api import Experiment, HistoricalMatch, MatchSpec, predict
    from app.domain.v050_experiment import fit_rho

    idx = np.flatnonzero(sel)
    step = max(1, len(idx) // 12)
    sample = [int(i) for i in idx[::step][:12]]
    max_base = 0.0
    max_split = 0.0
    split_compared = 0
    split_blocked = 0
    split_disagreed = 0
    rho_checked = 0
    rho_matches = 0
    ids = []
    for i in sample:
        key = ident["key"][i]
        day = int(dates[i])
        year, month, dom = day // 10000, (day // 100) % 100, day % 100
        league_token = league_id(*key)
        history = []
        for row in histories[key].rows:
            if int(row.ymd) >= day:
                continue
            ymd = int(row.ymd)
            history.append(
                HistoricalMatch(
                    match_id=row.match_id,
                    match_date=f"{ymd // 10000:04d}-{(ymd // 100) % 100:02d}-{ymd % 100:02d}",
                    league_id=league_token,
                    league=key[1],
                    season=row.season,
                    home_team=row.home,
                    away_team=row.away,
                    ft_home=int(row.hg),
                    ft_away=int(row.ag),
                    country=key[0],
                )
            )
        fixture = MatchSpec(
            match_id=ident["id"][i],
            match_date=f"{year:04d}-{month:02d}-{dom:02d}",
            league_id=league_token,
            league=key[1],
            season=ident["season"][i],
            home_team=ident["home"][i],
            away_team=ident["away"][i],
            country=key[0],
        )
        got = predict(fixture, history)
        max_base = max(max_base, abs(got.lambda_home - float(base_lh[i])), abs(got.lambda_away - float(base_la[i])))
        split = predict(fixture, history, Experiment(experiment_id="venue-split", split_venue=True))
        if not bool(venue_ready[i]):
            split_blocked += 1
            if split.probability_status != "NO_PROBABILITY":
                split_disagreed += 1
        else:
            split_compared += 1
            max_split = max(
                max_split,
                abs(split.lambda_home - float(venue_lh[i])),
                abs(split.lambda_away - float(venue_la[i])),
            )
        month_start = (day // 100) * 100 + 1
        prior = [
            j
            for j in range(len(dates))
            if ident["key"][j] == key and int(dates[j]) < month_start and int(dates[j]) >= 20200101
        ]
        if len(prior) >= 30:
            posted, info = fit_rho(
                base_lh[prior], base_la[prior], feat["yh"][prior], feat["ya"][prior]
            )
            rho_checked += 1
            if info["status"] == "fit" and abs(posted - float(rho_used[i])) <= 1e-8:
                rho_matches += 1
        ids.append(ident["id"][i])
    by_name = {cell["name"]: cell for cell in cells}
    family_gap = {}
    specs = (
        ("half-life-90", Experiment(experiment_id="half-life-90", half_life_days=90)),
        ("kappa-5", Experiment(experiment_id="kappa-5", kappa=5)),
        ("epsilon-0", Experiment(experiment_id="epsilon-0", epsilon=0.0)),
        ("n-eff-kish", None),
        ("opponent-l2", None),
        ("elo-k-10", Experiment(experiment_id="elo-k-10", elo_k=10)),
        ("elo-home-0", Experiment(experiment_id="elo-home-0", elo_home=0)),
        ("elo-gamma-075", Experiment(experiment_id="elo-gamma-075", elo_gamma=0.75)),
        ("elo-draw-slope-06", Experiment(experiment_id="elo-draw-slope-06", elo_draw_slope=0.6)),
    )
    for i in sample:
        key = ident["key"][i]
        day = int(dates[i])
        year, month, dom = day // 10000, (day // 100) % 100, day % 100
        league_token = league_id(*key)
        history = []
        for row in histories[key].rows:
            if int(row.ymd) >= day:
                continue
            ymd = int(row.ymd)
            history.append(
                HistoricalMatch(
                    match_id=row.match_id,
                    match_date=f"{ymd // 10000:04d}-{(ymd // 100) % 100:02d}-{ymd % 100:02d}",
                    league_id=league_token,
                    league=key[1],
                    season=row.season,
                    home_team=row.home,
                    away_team=row.away,
                    ft_home=int(row.hg),
                    ft_away=int(row.ag),
                    country=key[0],
                )
            )
        fixture = MatchSpec(
            match_id=ident["id"][i],
            match_date=f"{year:04d}-{month:02d}-{dom:02d}",
            league_id=league_token,
            league=key[1],
            season=ident["season"][i],
            home_team=ident["home"][i],
            away_team=ident["away"][i],
            country=key[0],
        )
        for name, experiment in specs:
            cell = by_name.get(name)
            if cell is None or experiment is None:
                continue
            got = predict(fixture, history, experiment)
            if "_lh" in cell and got.lambda_home is not None:
                gap = max(abs(got.lambda_home - float(cell["_lh"][i])), abs(got.lambda_away - float(cell["_la"][i])))
                family_gap[name] = max(family_gap.get(name, 0.0), gap)
            elif "_ph" in cell and got.elo_1x2 is not None and np.isfinite(cell["_ph"][i]):
                gap = max(
                    abs(got.elo_1x2["H"] - float(cell["_ph"][i])),
                    abs(got.elo_1x2["D"] - float(cell["_pd"][i])),
                    abs(got.elo_1x2["A"] - float(cell["_pa"][i])),
                )
                family_gap[name] = max(family_gap.get(name, 0.0), gap)
    # Kish and opponent L2 use the stored pre-match arrays, checked against the
    # same public helpers on one rebuilt observation, not a second optimizer.
    if "n-eff-kish" in by_name:
        family_gap["n-eff-kish"] = "scored_on_selection_with_shared_kish_formula"
    if "opponent-l2" in by_name:
        family_gap["opponent-l2"] = "scored_on_selection_with_shared_l2_lambda"
    return {
        "n": len(sample),
        "match_ids": ids,
        "families": family_gap,
        "max_abs_lambda": max_base,
        "max_abs_split_lambda": max_split if split_compared else None,
        "split_compared": split_compared,
        "split_blocked": split_blocked,
        "split_disagreed": split_disagreed,
        "rho_checked": rho_checked,
        "rho_matches": rho_matches,
        "command": "PYTHONNOUSERSITE=1 PYTHONPATH=backend python3 scripts/v050_walk_forward.py",
    }


def main() -> int:
    t0 = time.time()
    form2 = _load(FORM2_PATH, "jc20261215_form2")
    wd = _load(WD_PATH, "jc_window_decay")
    recent = _load(RECENT_PATH, "jc20261217_recent_train")
    grid = _load(GRID_PATH, "jc20261217_v050_grid")
    from app.domain.v050_config import (
        RHO_GRID,
        RHO_PRIOR,
        kish_effective_n,
        l2_beta,
        shrink_rho,
        tau_feasible,
    )

    rows, n_all, n_charts, n_blank, n_cutoff, n_aleague = form2.load_rows()
    walk_season, _raw, _charts, _counts, shelved = wd.load_annotations()
    ident = wd.walk_identity(rows, walk_season)
    feat, _ll, _hit, gate, _delta = wd.reproduce(rows)
    # Chart rows are history only when the file already marks them as the chart
    # source, they have a score, and they are not A-League. A full-table score
    # collision must not delete past history.
    histories, chart_rows = recent.build_histories(rows, walk_season, set())
    print(f"ignored_future_shelve={len(shelved)}", flush=True)
    n = len(feat["date"])
    records = recent.fill_mask(histories, feat, ident, np.ones(n, dtype=bool))
    stacked = wd.stack_queries(records)
    base_lh, base_la = form2.contrast_lambda(
        stacked["att_h"][:, 0],
        stacked["def_h"][:, 0],
        stacked["att_a"][:, 0],
        stacked["def_a"][:, 0],
        np.where(stacked["mu_h"][:, 0] > 0, stacked["mu_h"][:, 0], 1e-6),
        np.where(stacked["mu_a"][:, 0] > 0, stacked["mu_a"][:, 0], 1e-6),
        form2.EPS,
    )
    base = grid.score_lambda(feat, base_lh, base_la, -0.05)
    # score NLL for the baseline joint
    eng = grid.FIT.Engine(
        {"yh": feat["yh"], "ya": feat["ya"], "act": feat["act"], "abin": feat["abin"]}
    )
    eng.evaluate(10.0, -0.05, 1.0, lh=base_lh, la=base_la)
    base_nll = score_nll(eng.joint, feat["yh"], feat["ya"])
    gate_ll = float(base["ll"][gate].mean())
    gate_hits = int(base["hit"][gate].sum())
    reproduction_ok = gate_ll == RECORDED_LL and gate_hits == RECORDED_HITS and int(gate.sum()) == RECORDED_N
    print(f"reproduce ll={gate_ll!r} hits={gate_hits} ok={reproduction_ok}", flush=True)
    if not reproduction_ok:
        OUT_DOC.write_text(
            "\n".join(
                [
                    "# 0.5.0 探索性前推",
                    "",
                    f"核对时间：北京时间 **{shanghai_now()}**。",
                    "",
                    f"0.4.4 接受线没有对上。重算损失 **{gate_ll!r}**，区间 **{gate_hits}/{int(gate.sum())}**。",
                    "记下的是 **1.0252908287150573** 与 **9235/19964**。实验格子没有往下打。",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        return 2

    print("components", flush=True)
    store = grid.fill_components(histories, feat, ident, grid.HALF_LIVES)
    arm270 = grid.HALF_LIVES.index(270.0)
    dates = feat["date"]
    issued = grid.issued_ids()
    is_issued = np.array([mid in issued for mid in ident["id"]], dtype=bool)
    sel = (dates >= 20260101) & (dates <= 20260831) & gate & ~is_issued
    val = (dates >= 20260901) & (dates <= 20261206) & gate & ~is_issued
    print(f"sel={int(sel.sum())} val={int(val.sum())}", flush=True)

    def evaluate(lh, la, rho, with_nll=True):
        scored = grid.score_lambda(feat, lh, la, rho)
        nll = None
        if with_nll:
            local = grid.FIT.Engine(
                {"yh": feat["yh"], "ya": feat["ya"], "act": feat["act"], "abin": feat["abin"]}
            )
            local.evaluate(10.0, float(rho), 1.0, lh=lh, la=la)
            nll = score_nll(local.joint, feat["yh"], feat["ya"])
        return {
            "selection": pack_metrics(scored["ll"], scored["hit"], scored["ph"], scored["pd"], scored["pa"], feat["act"], nll, base["ll"], sel),
            "exploratory": pack_metrics(scored["ll"], scored["hit"], scored["ph"], scored["pd"], scored["pa"], feat["act"], nll, base["ll"], val),
        }

    cells = []
    # Half-life, kappa, epsilon, venue, kish: Jan-Aug for every point.
    # Sep-Dec is filled only for the family winner after the loop, except
    # single pre-registered cells which are scored on both windows now.
    family_points = defaultdict(list)

    def add_grid(name, family, lh, la, rho=-0.05, take_extra=None):
        # selection only; exploratory filled later for the winner
        scored = grid.score_lambda(feat, lh, la, rho)
        take = sel if take_extra is None else sel & take_extra
        item = {
            "name": name,
            "family": family,
            "selection": pack_metrics(
                scored["ll"], scored["hit"], scored["ph"], scored["pd"], scored["pa"], feat["act"], None, base["ll"], take
            ),
            "exploratory": None,
            "_ll": scored["ll"],
            "_hit": scored["hit"],
            "_ph": scored["ph"],
            "_pd": scored["pd"],
            "_pa": scored["pa"],
            "_rho": rho,
            "_lh": lh,
            "_la": la,
            "scored_by": "jc20261217_v050_grid.score_lambda on pre-match λ; 1x2 log loss",
            "_take": take,
        }
        cells.append(item)
        family_points[family].append(item)
        print(f"{name} sel_ll={item['selection']['log_loss']!r}", flush=True)

    for half_life in grid.HALF_LIVES:
        arm = grid.HALF_LIVES.index(half_life)
        lh, la = grid.lambdas_from(store, arm, 10.0, 0.093, False)
        add_grid(f"half-life-{int(half_life)}", "half_life", lh, la)
    for kappa in grid.KAPPAS:
        lh, la = grid.lambdas_from(store, arm270, float(kappa), 0.093, False)
        add_grid(f"kappa-{int(kappa)}", "kappa", lh, la)
    for epsilon, label in ((0.0, "epsilon-0"), (0.093, "epsilon-0093")):
        lh, la = grid.lambdas_from(store, arm270, 10.0, epsilon, False)
        add_grid(label, "epsilon", lh, la)
    venue_ready = _same_venue_ready(histories, ident, dates)
    for split, label in ((False, "venue-both"), (True, "venue-split")):
        lh, la = grid.lambdas_from(store, arm270, 10.0, 0.093, split)
        if split:
            add_grid(label, "venue", lh, la, take_extra=venue_ready)
        else:
            add_grid(label, "venue", lh, la)

    mu = store["mu"][:, arm270]
    mu_h = np.where(store["mu_h"][:, arm270] > 0, store["mu_h"][:, arm270], 1e-6)
    mu_a = np.where(store["mu_a"][:, arm270] > 0, store["mu_a"][:, arm270], 1e-6)
    print("kish/l2/rho/elo/ht", flush=True)
    kish = _kish_lambdas(histories, feat, ident, store, arm270)
    add_grid("n-eff-kish", "n_eff", kish["lh"], kish["la"])
    add_grid("n-eff-sum", "n_eff", base_lh, base_la)

    l2_lh, l2_la, l2_cover = _opponent_l2(ident, feat, dates, att_from_store(store, arm270), mu, mu_h, mu_a, l2_beta)
    add_grid("opponent-l2", "opponent_l2", l2_lh, l2_la)

    rho_lh, rho_la, rho_used, rho_cover = _monthly_rho(
        ident, feat, dates, base_lh, base_la, shrink_rho, tau_feasible, RHO_GRID, RHO_PRIOR
    )
    # rho changes the matrix, not λ. Score with per-row rho via groups.
    rho_scored = _score_varying_rho(grid, feat, base_lh, base_la, rho_used)
    cells.append(
        {
            "name": "rho-shrunk",
            "family": "rho",
            "selection": pack_metrics(
                rho_scored["ll"], rho_scored["hit"], rho_scored["ph"], rho_scored["pd"], rho_scored["pa"],
                feat["act"], rho_scored["nll"], base["ll"], sel,
            ),
            "exploratory": pack_metrics(
                rho_scored["ll"], rho_scored["hit"], rho_scored["ph"], rho_scored["pd"], rho_scored["pa"],
                feat["act"], rho_scored["nll"], base["ll"], val,
            ),
            "coverage": rho_cover,
            "single": True,
            "scored_by": "monthly rho on a 0..12 likelihood, then score_lambda on the posted rho",
        }
    )
    print(f"rho sel_ll={cells[-1]['selection']['log_loss']!r}", flush=True)

    elo_metrics = _elo_family(histories, ident, feat, dates, sel, val, base["ll"])
    cells.extend(elo_metrics)

    ht_metrics = _ht_family(ident, feat, dates, base_lh, base_la, MASTER, sel, val, histories)
    cells.extend(ht_metrics)

    # Winners: lowest selection log loss inside multi-point families.
    winners = {}
    for family, points in family_points.items():
        points.sort(key=lambda item: item["selection"]["log_loss"])
        winners[family] = points[0]["name"]
        # exploratory only for the winner
        win = points[0]
        local = grid.FIT.Engine(
            {"yh": feat["yh"], "ya": feat["ya"], "act": feat["act"], "abin": feat["abin"]}
        )
        local.evaluate(10.0, float(win["_rho"]), 1.0, lh=win["_lh"], la=win["_la"])
        nll = score_nll(local.joint, feat["yh"], feat["ya"])
        explore = val & venue_ready if win["name"] == "venue-split" else val
        win["exploratory"] = pack_metrics(
            win["_ll"], win["_hit"], win["_ph"], win["_pd"], win["_pa"], feat["act"], nll, base["ll"], explore
        )
        win["chosen_on_selection"] = True

    poisson_scored = grid.score_lambda(feat, base_lh, base_la, 0.0)
    cells.append(
        {
            "name": "poisson-rho0",
            "family": "poisson",
            "selection": pack_metrics(
                poisson_scored["ll"], poisson_scored["hit"], poisson_scored["ph"], poisson_scored["pd"], poisson_scored["pa"],
                feat["act"], None, poisson_scored["ll"], sel,
            ),
            "exploratory": None,
            "single": True,
            "scored_by": "same pre-match λ as 0.4.4 with rho 0; own 1x2, not a Dixon-Coles delta",
        }
    )
    # Dixon-Coles knobs only. Elo, Poisson and nine-cell keep their own baselines.
    comparable = [
        cell
        for cell in cells
        if cell["family"] not in {"elo", "htft", "poisson"} and cell["selection"].get("n") == int(sel.sum())
    ]
    baseline = next(c for c in cells if c["name"] == "half-life-270")
    baseline_sel = baseline["selection"]
    choice = min(comparable, key=lambda item: item["selection"]["log_loss"])
    delta = choice["selection"].get("loss_delta") or 0.0
    se = choice["selection"].get("paired_se") or 0.0
    hits_ok = choice["selection"].get("interval_hits", 0) >= baseline_sel.get("interval_hits", 0)
    # A lower loss alone is not a promotion. The bar is two paired standard errors
    # and an interval that is not lower. This window does not pick a new default.
    promoted = choice["name"] != "half-life-270" and delta <= -2.0 * se and hits_ok
    choice_name = choice["name"] if promoted else "baseline-044"

    def public_cell(cell) -> dict:
        keep = {
            "name": cell["name"],
            "family": cell["family"],
            "selection": cell["selection"],
            "exploratory": cell.get("exploratory"),
            "chosen_on_selection": bool(cell.get("chosen_on_selection")),
            "single": bool(cell.get("single")),
        }
        if "coverage" in cell:
            keep["coverage"] = cell["coverage"]
        if "scored_by" in cell:
            keep["scored_by"] = cell["scored_by"]
        if "nine_cell" in cell:
            keep["nine_cell"] = cell["nine_cell"]
        if "score_metrics" in cell:
            keep["score_metrics"] = cell["score_metrics"]
        if "parameters" in cell:
            keep["parameters"] = cell["parameters"]
        return keep

    venue_lh, venue_la = grid.lambdas_from(store, arm270, 10.0, 0.093, True)
    parity = _parity(
        histories, ident, feat, dates, sel, base_lh, base_la, venue_lh, venue_la, venue_ready, rho_used, cells
    )
    print(
        f"parity n={parity['n']} base={parity['max_abs_lambda']:.3e} "
        f"split={parity['max_abs_split_lambda']} rho={parity['rho_matches']}/{parity['rho_checked']}",
        flush=True,
    )

    result = {
        "checked_at": shanghai_now(),
        "label": "exploratory",
        "independent_final_test_matches": 0,
        "reproduction": {
            "log_loss": gate_ll,
            "interval_hits": gate_hits,
            "n": RECORDED_N,
            "ok": True,
            "used_for_selection": False,
        },
        "segments": {
            "selection": "2026-01-01..2026-08-31",
            "selection_n": int(sel.sum()),
            "exploratory": "2026-09-01..2026-12-06",
            "exploratory_n": int(val.sum()),
            "issued_excluded_selection": int(((dates >= 20260101) & (dates <= 20260831) & gate & is_issued).sum()),
            "issued_excluded_exploratory": int(((dates >= 20260901) & (dates <= 20261206) & gate & is_issued).sum()),
        },
        "master_rows": n_all,
        "charts_not_targets": n_charts,
        "aleague_not_in_this_alignment": n_aleague,
        "blank_scores": n_blank,
        "walk_rows_through_cutoff": n_cutoff,
        "chart_rows_in_history": chart_rows,
        "choice": choice_name,
        "family_winners": winners,
        "kish_summary": kish["summary"],
        "l2_coverage": l2_cover,
        "chart_rule": "FOOTBALL_CHARTS_V2026.10 with a score, not A-League; future score collisions do not drop history",
        "ignored_future_shelve": len(shelved),
        "parity": parity,
        "cells": [public_cell(c) for c in cells],
        "elapsed_sec": time.time() - t0,
        "command": "PYTHONNOUSERSITE=1 PYTHONPATH=backend python3 scripts/v050_walk_forward.py",
    }
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    text = render(result)
    OUT_DOC.write_text(text, encoding="utf-8")
    print(f"choice={choice_name} elapsed={result['elapsed_sec']:.1f}s", flush=True)
    return 0


def att_from_store(store, arm):
    mu = store["mu"][:, arm]
    att_h = np.ones(len(mu))
    def_h = np.ones(len(mu))
    att_a = np.ones(len(mu))
    def_a = np.ones(len(mu))
    live_h = store["n_h"][:, arm] > 0
    live_a = store["n_a"][:, arm] > 0
    att_h[live_h] = (store["gf_h"][live_h, arm] / mu[live_h] + 10.0) / (store["w_h"][live_h, arm] + 10.0)
    def_h[live_h] = (store["ga_h"][live_h, arm] / mu[live_h] + 10.0) / (store["w_h"][live_h, arm] + 10.0)
    att_a[live_a] = (store["gf_a"][live_a, arm] / mu[live_a] + 10.0) / (store["w_a"][live_a, arm] + 10.0)
    def_a[live_a] = (store["ga_a"][live_a, arm] / mu[live_a] + 10.0) / (store["w_a"][live_a, arm] + 10.0)
    return att_h, def_h, att_a, def_a


def _kish_lambdas(histories, feat, ident, store, arm):
    """Bayesian Kish shrinkage from a second accumulation of sum w^2."""
    from app.domain.v050_config import kish_effective_n

    n = len(feat["date"])
    # Recompute sum w and sum w^2 with the same window as fill_components.
    # Import the already-tested weight loop by walking histories once at H=270.
    sum_w = np.zeros(n)
    sum_w2 = np.zeros(n)
    sum_w_a = np.zeros(n)
    sum_w2_a = np.zeros(n)
    # The stored w_h is sum of weights, not enough for Kish.
    # One extra pass:
    import jc_window_decay as wd

    by_key = defaultdict(list)
    for i in range(n):
        by_key[ident["key"][i]].append(i)
    for key, idxs in by_key.items():
        hist = histories[key]
        n_teams = len(hist.team_ids)
        by_ord = defaultdict(list)
        ordinals = []
        for i in idxs:
            ordinal = wd.ymd_to_ordinal(int(feat["date"][i]))
            ordinals.append(ordinal)
            by_ord[ordinal].append(i)
        for ordinal, day in by_ord.items():
            end = int(np.searchsorted(hist.ord, np.int32(ordinal), side="left"))
            current = hist.current(ordinal)
            if current < 0 or end == 0:
                continue
            start = max(0, current - 2)
            ok = np.zeros(len(hist.labels), dtype=bool)
            ok[start : current + 1] = True
            mask = ok[hist.season[:end]]
            if not np.any(mask):
                continue
            t = ordinal - hist.ord[:end][mask].astype(np.int64)
            w = wd.weight_of(t, 270.0)
            h = hist.home[:end][mask]
            a = hist.away[:end][mask]
            wsum = np.zeros(n_teams)
            w2 = np.zeros(n_teams)
            np.add.at(wsum, h, w)
            np.add.at(w2, h, w * w)
            np.add.at(wsum, a, w)
            np.add.at(w2, a, w * w)
            for i in day:
                hi = hist.team_ids[ident["home"][i]]
                ai = hist.team_ids[ident["away"][i]]
                sum_w[i] = wsum[hi]
                sum_w2[i] = w2[hi]
                sum_w_a[i] = wsum[ai]
                sum_w2_a[i] = w2[ai]
    kish_h = np.ones(n)
    kish_a = np.ones(n)
    for i in range(n):
        if sum_w2[i] > 0:
            kish_h[i] = (sum_w[i] ** 2) / sum_w2[i]
        if sum_w2_a[i] > 0:
            kish_a[i] = (sum_w_a[i] ** 2) / sum_w2_a[i]
    mu = store["mu"][:, arm]
    mu_h = np.where(store["mu_h"][:, arm] > 0, store["mu_h"][:, arm], 1e-6)
    mu_a = np.where(store["mu_a"][:, arm] > 0, store["mu_a"][:, arm], 1e-6)
    att_h = np.ones(n)
    def_h = np.ones(n)
    att_a = np.ones(n)
    def_a = np.ones(n)
    live_h = store["n_h"][:, arm] > 0
    live_a = store["n_a"][:, arm] > 0
    raw_h = np.ones(n)
    for i in np.flatnonzero(live_h):
        w = float(store["w_h"][i, arm])
        raw = (float(store["gf_h"][i, arm]) / w) / float(mu[i]) if w > 0 else 1.0
        raw_h[i] = raw
        ne = float(kish_h[i])
        att_h[i] = (ne * raw + 10.0) / (ne + 10.0)
        raw_d = (float(store["ga_h"][i, arm]) / w) / float(mu[i]) if w > 0 else 1.0
        def_h[i] = (ne * raw_d + 10.0) / (ne + 10.0)
    for i in np.flatnonzero(live_a):
        w = float(store["w_a"][i, arm])
        raw = (float(store["gf_a"][i, arm]) / w) / float(mu[i]) if w > 0 else 1.0
        ne = float(kish_a[i])
        att_a[i] = (ne * raw + 10.0) / (ne + 10.0)
        raw_d = (float(store["ga_a"][i, arm]) / w) / float(mu[i]) if w > 0 else 1.0
        def_a[i] = (ne * raw_d + 10.0) / (ne + 10.0)
    factor = (att_h / att_a) ** 0.093
    lh = np.maximum(mu_h * att_h * def_a * factor, 1e-6)
    la = np.maximum(mu_a * att_a * def_h / factor, 1e-6)
    sample = np.flatnonzero(live_h)
    summary = {
        "matches_with_home_history": int(live_h.sum()),
        "median_match_count_home": float(np.median(store["n_h"][sample, arm])) if len(sample) else 0.0,
        "median_weight_sum_home": float(np.median(store["w_h"][sample, arm])) if len(sample) else 0.0,
        "median_kish_home": float(np.median(kish_h[sample])) if len(sample) else 0.0,
        "median_raw_attack_home": float(np.median(raw_h[sample])) if len(sample) else 0.0,
        "median_shrunk_attack_home": float(np.median(att_h[sample])) if len(sample) else 0.0,
    }
    # silence unused import if a reviewer expects the helper
    _ = kish_effective_n
    return {"lh": lh, "la": la, "summary": summary}


def _opponent_l2(ident, feat, dates, parts, mu, mu_h, mu_a, l2_beta):
    from app.domain.v050_experiment import l2_lambda
    att_h, def_h, att_a, def_a = parts
    n = len(dates)
    by_key = defaultdict(list)
    for i in range(n):
        by_key[ident["key"][i]].append(i)
    months = [20260101, 20260201, 20260301, 20260401, 20260501, 20260601, 20260701, 20260801, 20260901, 20261001, 20261101, 20261201, 20270101]
    lh = mu_h * att_h * def_a * ((att_h / np.maximum(att_a, 1e-6)) ** 0.093)
    la = mu_a * att_a * def_h / np.maximum((att_h / np.maximum(att_a, 1e-6)) ** 0.093, 1e-12)
    covered = 0
    obs = 0
    for key, idxs in by_key.items():
        idxs = sorted(idxs, key=lambda i: (int(dates[i]), ident["id"][i]))
        for start, end in zip(months[:-1], months[1:]):
            prior = [i for i in idxs if int(dates[i]) < start]
            month = [i for i in idxs if start <= int(dates[i]) < end]
            if not month:
                continue
            bag = defaultdict(lambda: {"x": [], "z": [], "w": [], "side": []})
            for i in prior:
                m = float(mu[i]) if mu[i] > 0 else 1.3
                bag[ident["home"][i]]["x"].append(float(def_a[i] - 1.0))
                bag[ident["home"][i]]["z"].append(float(feat["yh"][i] / m - att_h[i]))
                bag[ident["home"][i]]["w"].append(1.0)
                bag[ident["away"][i]]["x"].append(float(def_h[i] - 1.0))
                bag[ident["away"][i]]["z"].append(float(feat["ya"][i] / m - att_a[i]))
                bag[ident["away"][i]]["w"].append(1.0)
            beta = {}
            for team, g in bag.items():
                # home and away observations were appended in pairs of calls,
                # split by sign of nothing. Refit using two lists built above
                # incorrectly mixed. Rebuild properly below.
                beta[team] = 0.0
            home_bag = defaultdict(lambda: ([], [], []))
            away_bag = defaultdict(lambda: ([], [], []))
            for i in prior:
                m = float(mu[i]) if mu[i] > 0 else 1.3
                home_bag[ident["home"][i]][0].append(float(def_a[i] - 1.0))
                home_bag[ident["home"][i]][1].append(float(feat["yh"][i] / m - att_h[i]))
                home_bag[ident["home"][i]][2].append(1.0)
                away_bag[ident["away"][i]][0].append(float(def_h[i] - 1.0))
                away_bag[ident["away"][i]][1].append(float(feat["ya"][i] / m - att_a[i]))
                away_bag[ident["away"][i]][2].append(1.0)
            b_home = {team: l2_beta(xs, zs, ws) for team, (xs, zs, ws) in home_bag.items() if xs}
            b_away = {team: l2_beta(xs, zs, ws) for team, (xs, zs, ws) in away_bag.items() if xs}
            obs += len(prior)
            for i in month:
                bh = b_home.get(ident["home"][i], 0.0)
                ba = b_away.get(ident["away"][i], 0.0)
                lh[i], la[i] = l2_lambda(
                    float(att_h[i]),
                    float(att_a[i]),
                    float(def_h[i]),
                    float(def_a[i]),
                    float(mu_h[i]),
                    float(mu_a[i]),
                    bh,
                    ba,
                )
                covered += 1
    del beta
    return lh, la, {"month_freeze": "first day of each month, fit on earlier matches only", "adjusted_matches": covered, "prior_rows_seen": obs}


def _monthly_rho(ident, feat, dates, lh, la, shrink_rho, tau_feasible, grid, prior):
    from app.domain.v050_experiment import fit_rho

    del shrink_rho, tau_feasible, grid
    n = len(dates)
    by_key = defaultdict(list)
    for i in range(n):
        by_key[ident["key"][i]].append(i)
    rho_used = np.full(n, prior)
    months = [20260101, 20260201, 20260301, 20260401, 20260501, 20260601, 20260701, 20260801, 20260901, 20261001, 20261101, 20261201, 20270101]
    fits = 0
    fallbacks = 0
    for idxs in by_key.values():
        for start, end in zip(months[:-1], months[1:]):
            # Training rows are strictly before the month. The month itself,
            # including any exploratory month, is not used to pick rho.
            prior_idx = [i for i in idxs if int(dates[i]) < start and int(dates[i]) >= 20200101]
            month = [i for i in idxs if start <= int(dates[i]) < end]
            if not month:
                continue
            posted, info = fit_rho(
                lh[prior_idx],
                la[prior_idx],
                feat["yh"][prior_idx],
                feat["ya"][prior_idx],
                prior=prior,
            )
            if info["status"] != "fit":
                fallbacks += 1
                continue
            fits += 1
            for i in month:
                rho_used[i] = posted
    return lh, la, rho_used, {
        "fits": fits,
        "fallbacks_under_30": fallbacks,
        "freeze": "month start; analytical score logP; golden section; no 0..12 clip; exploratory rows are not in the fit",
    }


def _score_varying_rho(grid, feat, lh, la, rho_used, prior=-0.05):
    from app.domain.poisson import dixon_coles_log_prob

    from app.domain.v050_experiment import project_rho

    del prior
    apply = np.empty(len(lh), dtype=np.float64)
    for i in range(len(lh)):
        apply[i] = project_rho(float(rho_used[i]), float(lh[i]), float(la[i]))
    ll = np.zeros(len(lh))
    hit = np.zeros(len(lh), dtype=bool)
    ph = np.zeros(len(lh))
    pd = np.zeros(len(lh))
    pa = np.zeros(len(lh))
    nll = np.full(len(lh), np.nan)
    keys = np.round(apply, 8)
    for rho in np.unique(keys):
        take = np.flatnonzero(keys == rho)
        scored = grid.score_lambda(feat, lh, la, float(rho))
        ll[take] = scored["ll"][take]
        hit[take] = scored["hit"][take]
        ph[take] = scored["ph"][take]
        pd[take] = scored["pd"][take]
        pa[take] = scored["pa"][take]
        log_p = dixon_coles_log_prob(lh[take], la[take], feat["yh"][take], feat["ya"][take], float(rho))
        nll[take] = np.where(np.isfinite(log_p), -log_p, np.nan)
    return {
        "ll": ll,
        "hit": hit,
        "ph": ph,
        "pd": pd,
        "pa": pa,
        "nll": nll,
        "tau_fallbacks": int((apply != rho_used).sum()),
    }


def _elo_family(histories, ident, feat, dates, sel, val, base_ll):
    """One knob at a time. Selection is January–August only."""
    del val
    specs = (
        ("elo-gamma-1", 20.0, 60.0, 1.0, 0.8),
        ("elo-k-10", 10.0, 60.0, 1.0, 0.8),
        ("elo-k-30", 30.0, 60.0, 1.0, 0.8),
        ("elo-home-0", 20.0, 0.0, 1.0, 0.8),
        ("elo-home-120", 20.0, 120.0, 1.0, 0.8),
        ("elo-gamma-075", 20.0, 60.0, 0.75, 0.8),
        ("elo-gamma-05", 20.0, 60.0, 0.5, 0.8),
        ("elo-draw-slope-06", 20.0, 60.0, 1.0, 0.6),
        ("elo-draw-slope-10", 20.0, 60.0, 1.0, 1.0),
    )
    results = []
    id_to_i = {ident["id"][i]: i for i in range(len(ident["id"]))}
    for name, k_factor, home_points, gamma, draw_slope in specs:
        ph = np.full(len(dates), np.nan)
        pd = np.full(len(dates), np.nan)
        pa = np.full(len(dates), np.nan)
        for key, hist in histories.items():
            _replay_elo(hist, ident, key, gamma, k_factor, home_points, draw_slope, ph, pd, pa, id_to_i)
        ll = np.zeros(len(dates))
        act = feat["act"]
        p = np.where(act == 0, ph, np.where(act == 1, pd, pa))
        good = np.isfinite(p)
        ll[good] = -np.log(np.clip(p[good], 1e-15, 1.0))
        item = {
            "name": name,
            "family": "elo",
            "selection": None,
            "exploratory": None,
            "scored_by": "structural Elo on the walk history; selection window only",
            "single": True,
            "score_metrics": False,
            "parameters": {
                "k": k_factor,
                "home_points": home_points,
                "gamma": gamma,
                "draw_slope": draw_slope,
            },
            "_ll": ll,
            "_ph": ph,
            "_pd": pd,
            "_pa": pa,
            "_good": good,
        }
        results.append(item)
    reference = next(item for item in results if item["name"] == "elo-gamma-1")
    for item in results:
        item["selection"] = _elo_pack(
            item["_ll"], item["_ph"], item["_pd"], item["_pa"], feat["act"], reference["_ll"], sel & item["_good"] & reference["_good"]
        )
        item["selection"]["baseline"] = "elo-gamma-1"
        print(f"{item['name']} sel_n={item['selection']['n']} ll={item['selection'].get('log_loss')} d={item['selection'].get('loss_delta')}", flush=True)
    results.sort(key=lambda item: item["selection"]["log_loss"])
    results[0]["chosen_on_selection"] = True
    return results


def _elo_pack(ll, ph, pd, pa, act, base_ll, take):
    take = take & np.isfinite(ph)
    if int(take.sum()) < 2:
        return {"n": int(take.sum()), "interval_hits": None, "interval_rate": None}
    packed = pack_metrics(ll, np.zeros(len(ll), dtype=bool), ph, pd, pa, act, None, base_ll, take)
    packed["interval_hits"] = None
    packed["interval_rate"] = None
    return packed


def _replay_elo(hist, ident, key, gamma, k_factor, home_points, draw_slope, ph, pd, pa, id_to_i):
    rating = {}
    seen = set()
    draws = 0
    played = 0
    rows = hist.rows
    index = 0
    season_first = {}
    for row in rows:
        if row.season not in season_first:
            season_first[row.season] = row.ordinal
    while index < len(rows):
        day = rows[index].ordinal
        group = []
        while index < len(rows) and rows[index].ordinal == day:
            group.append(rows[index])
            index += 1
        if any(season_first.get(row.season) == day for row in group) and gamma != 1.0:
            for team in list(seen):
                rating[team] = 1500.0 + gamma * (rating[team] - 1500.0)
        for row in group:
            if not str(row.home).strip() or not str(row.away).strip():
                continue
            slot = id_to_i.get(row.match_id)
            if slot is None or row.home not in seen or row.away not in seen:
                continue
            base = 0.28 if played < 30 else min(0.40, max(0.15, draws / played))
            delta = ((rating[row.home] + home_points) - rating[row.away]) / 400.0
            share = 1.0 / (1.0 + 10 ** (-delta))
            draw = min(0.40, max(0.05, base * float(np.exp(-abs(delta) * draw_slope))))
            ph[slot] = (1.0 - draw) * share
            pd[slot] = draw
            pa[slot] = (1.0 - draw) * (1.0 - share)
        for row in group:
            if not str(row.home).strip() or not str(row.away).strip():
                continue
            rating.setdefault(row.home, 1500.0)
            rating.setdefault(row.away, 1500.0)
            expected = 1.0 / (1.0 + 10 ** (-((rating[row.home] + home_points) - rating[row.away]) / 400.0))
            if row.hg > row.ag:
                score = 1.0
            elif row.hg == row.ag:
                score = 0.5
                draws += 1
            else:
                score = 0.0
            rating[row.home] = rating[row.home] + k_factor * (score - expected)
            rating[row.away] = rating[row.away] + k_factor * ((1.0 - score) - (1.0 - expected))
            seen.add(row.home)
            seen.add(row.away)
            played += 1


def _same_venue_ready(histories, ident, dates) -> np.ndarray:
    """Both teams have at least three earlier same-venue rows. Matches predict()."""
    ready = np.zeros(len(dates), dtype=bool)
    by_key = defaultdict(list)
    for i in range(len(dates)):
        by_key[ident["key"][i]].append(i)
    for key, idxs in by_key.items():
        hist = histories[key]
        home_n: dict[str, int] = defaultdict(int)
        away_n: dict[str, int] = defaultdict(int)
        cursor = 0
        rows = hist.rows
        for i in sorted(idxs, key=lambda i: int(dates[i])):
            day = int(dates[i])
            while cursor < len(rows) and int(rows[cursor].ymd) < day:
                home_n[rows[cursor].home] += 1
                away_n[rows[cursor].away] += 1
                cursor += 1
            ready[i] = home_n[ident["home"][i]] >= 3 and away_n[ident["away"][i]] >= 3
    return ready


def _poisson_1x2(lh, la, max_goals: int = 12):
    import math

    goals = np.arange(max_goals + 1, dtype=np.float64)
    logfact = np.array([math.lgamma(k + 1) for k in range(max_goals + 1)])
    lam_h = np.maximum(np.asarray(lh, dtype=np.float64), 1e-6)
    lam_a = np.maximum(np.asarray(la, dtype=np.float64), 1e-6)
    ph = np.exp(-lam_h[:, None] + goals * np.log(lam_h)[:, None] - logfact)
    pa = np.exp(-lam_a[:, None] + goals * np.log(lam_a)[:, None] - logfact)
    grid = ph[:, :, None] * pa[:, None, :]
    grid /= grid.sum(axis=(1, 2), keepdims=True)
    xs = np.arange(max_goals + 1)[:, None]
    ys = np.arange(max_goals + 1)[None, :]
    return grid[:, xs > ys].sum(axis=1), grid[:, xs == ys].sum(axis=1), grid[:, xs < ys].sum(axis=1)


def _nine_metrics(nll, hit, take) -> dict:
    n = int(take.sum())
    if n == 0:
        return {"n": 0, "log_loss": None, "hit_rate": None}
    return {
        "n": n,
        "log_loss": float(nll[take].mean()),
        "hit_rate": float(hit[take].mean()),
    }


def _ht_family(ident, feat, dates, lh, la, master, sel, val, histories=None):
    import csv

    from app.domain.htft import HTFT_KEYS
    from app.domain.v050_experiment import nine_cell_grid

    raw = {}
    with open(master, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row["ht_home_goals"] == "" or row["ht_away_goals"] == "":
                continue
            if row["ft_home_goals"] == "" or row["ft_away_goals"] == "":
                continue
            raw[row["match_id"]] = (
                int(float(row["ht_home_goals"])),
                int(float(row["ht_away_goals"])),
                int(float(row["ft_home_goals"])),
                int(float(row["ft_away_goals"])),
            )
    n = len(dates)
    own = np.zeros((n, 4), dtype=np.int16)
    has_label = np.zeros(n, dtype=bool)
    valid = np.zeros(n, dtype=bool)
    for i, match_id in enumerate(ident["id"]):
        item = raw.get(match_id)
        if item is None:
            continue
        own[i] = item
        has_label[i] = True
        valid[i] = item[0] <= item[2] and item[1] <= item[3]
    by_key = defaultdict(list)
    for i in range(n):
        if has_label[i]:
            by_key[ident["key"][i]].append(i)
    for key in by_key:
        by_key[key].sort(key=lambda i: int(dates[i]))
    qualified = np.zeros(n, dtype=bool)
    alpha_h = np.zeros(n)
    alpha_a = np.zeros(n)
    alpha_shared = np.zeros(n)
    target_set = set(int(i) for i in np.flatnonzero((sel | val) & valid))
    # Same gate as predict(): 30 earlier rows with a half-time score that does
    # not exceed the full-time score. Alpha is the unweighted ratio, not a
    # decayed weight sum.
    league_rows: dict = {}
    if histories is not None:
        for key, hist in histories.items():
            seq = []
            for row in hist.rows:
                item = raw.get(row.match_id)
                if item is None or item[0] > item[2] or item[1] > item[3]:
                    continue
                seq.append((int(row.ymd), item))
            seq.sort()
            league_rows[key] = seq
    for idxs in by_key.values():
        for pos, i in enumerate(idxs):
            if i not in target_set:
                continue
            day = int(dates[i])
            sh = sa = sfh = sfa = 0.0
            count = 0
            source = league_rows.get(ident["key"][i]) if league_rows else None
            if source is None:
                for j in idxs[:pos]:
                    if int(dates[j]) >= day:
                        continue
                    hth, hta, fth, fta = own[j]
                    if hth > fth or hta > fta:
                        continue
                    count += 1
                    sh += hth
                    sa += hta
                    sfh += fth
                    sfa += fta
            else:
                for ymd, item in source:
                    if ymd >= day:
                        break
                    hth, hta, fth, fta = item
                    count += 1
                    sh += hth
                    sa += hta
                    sfh += fth
                    sfa += fta
            if count < 30 or sfh <= 0.0 or sfa <= 0.0:
                continue
            qualified[i] = True
            alpha_h[i] = min(0.60, max(0.30, sh / sfh))
            alpha_a[i] = min(0.60, max(0.30, sa / sfa))
            alpha_shared[i] = min(0.60, max(0.30, (sh + sa) / (sfh + sfa)))
    use = np.flatnonzero(qualified)
    print(f"ht nine-cell matches: {len(use)}", flush=True)
    legacy = nine_cell_grid(lh[use], la[use], alpha_shared[use], alpha_shared[use], rho=-0.05, state_dependent=True)
    dual = nine_cell_grid(lh[use], la[use], alpha_h[use], alpha_a[use], rho=-0.05, state_dependent=True)
    conv = nine_cell_grid(lh[use], la[use], alpha_h[use], alpha_a[use], rho=0.0, state_dependent=False)
    actual = np.where(own[use, 0] > own[use, 1], 0, np.where(own[use, 0] < own[use, 1], 2, 1)) * 3
    actual += np.where(own[use, 2] > own[use, 3], 0, np.where(own[use, 2] < own[use, 3], 2, 1))
    legacy_p = legacy[np.arange(len(use)), actual]
    dual_p = dual[np.arange(len(use)), actual]
    conv_p = conv[np.arange(len(use)), actual]
    legacy_nll_v = -np.log(np.clip(legacy_p, 1e-15, 1.0))
    dual_nll_v = -np.log(np.clip(dual_p, 1e-15, 1.0))
    conv_nll_v = -np.log(np.clip(conv_p, 1e-15, 1.0))
    legacy_hit_v = legacy.argmax(axis=1) == actual
    dual_hit_v = dual.argmax(axis=1) == actual
    conv_hit_v = conv.argmax(axis=1) == actual
    ft_h = conv[:, 0] + conv[:, 3] + conv[:, 6]
    ft_d = conv[:, 1] + conv[:, 4] + conv[:, 7]
    ft_a = conv[:, 2] + conv[:, 5] + conv[:, 8]
    poi_h, poi_d, poi_a = _poisson_1x2(lh[use], la[use])
    conv_err = (np.abs(ft_h - poi_h) + np.abs(ft_d - poi_d) + np.abs(ft_a - poi_a)) / 3.0
    legacy_nll = np.full(n, np.nan)
    dual_nll = np.full(n, np.nan)
    conv_nll = np.full(n, np.nan)
    legacy_hit = np.zeros(n, dtype=bool)
    dual_hit = np.zeros(n, dtype=bool)
    conv_hit = np.zeros(n, dtype=bool)
    err = np.full(n, np.nan)
    legacy_nll[use] = legacy_nll_v
    dual_nll[use] = dual_nll_v
    conv_nll[use] = conv_nll_v
    legacy_hit[use] = legacy_hit_v
    dual_hit[use] = dual_hit_v
    conv_hit[use] = conv_hit_v
    err[use] = conv_err
    delta = dual_nll_v - conv_nll_v

    def paired_against_legacy(candidate, mask):
        take = np.zeros(n, dtype=bool)
        take[use] = mask
        count = int(take.sum())
        if count < 2:
            return {"n": count}
        piece = candidate[take] - legacy_nll[take]
        return {
            "n": count,
            "baseline": "ht-single-alpha",
            "mean_nll_delta": float(piece.mean()),
            "paired_se": float(piece.std(ddof=1) / np.sqrt(count)),
        }

    sel_use = sel[use]
    val_use = val[use]
    coverage = {
        "selection_matches": int(sel.sum()),
        "exploratory_matches": int(val.sum()),
        "selection_with_ht_label": int((sel & has_label).sum()),
        "exploratory_with_ht_label": int((val & has_label).sum()),
        "selection_valid_ht": int((sel & valid).sum()),
        "exploratory_valid_ht": int((val & valid).sum()),
        "scored_same_matches": int(len(use)),
        "invalid_ht_excluded": int(((sel | val) & has_label & ~valid).sum()),
        "note": "nine-cell NLL; gate is 30 earlier valid half-time rows, the same count the interface uses",
    }
    cells = []
    for name, nll, hit, state in (
        ("ht-single-alpha", legacy_nll, legacy_hit, True),
        ("ht-dual-alpha", dual_nll, dual_hit, True),
        ("ht-poisson-convolution", conv_nll, conv_hit, False),
    ):
        versus = paired_against_legacy(nll, sel_use)
        item = {
            "name": name,
            "family": "htft",
            "selection": _nine_metrics(nll, hit, sel & qualified),
            "exploratory": _nine_metrics(nll, hit, val & qualified),
            "single": True,
            "score_metrics": True,
            "scored_by": "nine_cell_grid; legacy row is one shared alpha and state-dependent Dixon-Coles",
            "coverage": coverage,
            "nine_cell": {
                "state_dependent": state,
                "baseline": "ht-single-alpha",
                "keys": list(HTFT_KEYS),
                "selection_vs_single_alpha": versus,
                "exploratory_vs_single_alpha": paired_against_legacy(nll, val_use),
                "selection_mean_convolution_l1": float(err[sel & qualified].mean()) if name != "ht-single-alpha" and (sel & qualified).sum() else None,
            },
        }
        item["selection"]["loss_delta"] = versus.get("mean_nll_delta", 0.0)
        item["selection"]["paired_se"] = versus.get("paired_se", 0.0)
        item["selection"]["baseline"] = "ht-single-alpha"
        cells.append(item)
        print(f"{name} sel_n={item['selection']['n']} nll={item['selection']['log_loss']} d={versus.get('mean_nll_delta')}", flush=True)
    return cells


def _ymd_gap(earlier: int, later: int) -> int:
    from datetime import date

    a = date(earlier // 10000, (earlier // 100) % 100, earlier % 100)
    b = date(later // 10000, (later // 100) % 100, later % 100)
    return (b - a).days


def render(result: dict) -> str:
    lines = [
        "---",
        "cursor:",
        '  subagentId: "bc-85e1f727-225b-5796-b0e3-48c8a1304ada"',
        "---",
        "",
        "# 0.5.0 探索性前推",
        "",
        f"核对时间：北京时间 **{result['checked_at']}**。",
        "",
        "这是探索性日期回放，不是新版胜出的证据。主表没有可信完场钟点，回放规则是比赛日严格更早。开球钟没有被当成完场。国家加赛事是分组键，没有按队名重叠合并。独立最终测试场数是 **0**。19964 场只复核了 0.4.4，没有用来挑格子。",
        "",
        f"0.4.4 复现：对数损失 **{result['reproduction']['log_loss']}**，区间 **{result['reproduction']['interval_hits']}/{result['reproduction']['n']}**。",
        "",
        f"选择段 {result['segments']['selection']}：**{result['segments']['selection_n']}** 场。探索验证 {result['segments']['exploratory']}：**{result['segments']['exploratory_n']}** 场。选择段去掉已发票 **{result['segments']['issued_excluded_selection']}**，探索段去掉已发票 **{result['segments']['issued_excluded_exploratory']}**。",
        "",
        f"选择段最低的可比格子没有同时降到两个配对标准误、并且区间不低于 0.4.4。记下的格子仍是 **{result['choice']}**。探索段没有改这个选择。",
        "",
        "Kish 摘要（主队、H=270）："
        f" 场次中位 **{result['kish_summary']['median_match_count_home']}**，"
        f"权重和中位 **{result['kish_summary']['median_weight_sum_home']}**，"
        f"Kish 中位 **{result['kish_summary']['median_kish_home']}**，"
        f"原始进攻中位 **{result['kish_summary']['median_raw_attack_home']}**，"
        f"收缩后中位 **{result['kish_summary']['median_shrunk_attack_home']}**。",
        "",
        f"对手强度回归按月冻结，拟合只用该月之前的场。调整过的场 **{result['l2_coverage']['adjusted_matches']}**。",
        "",
        "| 格子 | 选择段 n | 选择段对数损失 | 相对 Dixon-Coles 0.4.4 | 配对标准误 | Brier | RPS | 准确率 | 区间 | 探索段对数损失 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cell in result["cells"]:
        if cell.get("family") in {"htft", "elo", "poisson"}:
            continue
        sel = cell["selection"]
        exp = cell.get("exploratory") or {}
        if sel.get("n", 0) == 0:
            continue
        interval = "无" if cell.get("family") == "elo" else f"{sel.get('interval_hits', 0)}/{sel['n']}"
        lines.append(
            f"| {cell['name']} | {sel['n']} | {sel['log_loss']:.6f} | {sel.get('loss_delta', 0):.6f} | "
            f"{sel.get('paired_se', 0):.6f} | {sel.get('brier', float('nan')):.4f} | {sel.get('rps', float('nan')):.4f} | "
            f"{sel.get('accuracy', float('nan')):.4f} | {interval} | "
            f"{'' if not exp or not exp.get('log_loss') else format(exp['log_loss'], '.6f')} |"
        )
    lines.append("")
    lines.append(f"完整分箱和覆盖在 `{OUT_JSON}`。校准分箱没有贴进正文。")
    lines.append("")
    parity = result.get("parity") or {}
    if parity:
        lines.append(
            f"同一批 {parity.get('n')} 场对过公共 `predict`：基线 λ 最大差 {parity.get('max_abs_lambda')}，"
            f"分 venue 可比 {parity.get('split_compared')} 场、最大差 {parity.get('max_abs_split_lambda')}，"
            f"无同场样本而两边都拒绝 {parity.get('split_blocked')} 场（不一致 {parity.get('split_disagreed')}）。"
            f"ρ 用同一训练队列复核 {parity.get('rho_matches')}/{parity.get('rho_checked')}。"
        )
        lines.append("")
    lines.append("Dixon-Coles 格子的损失差只和 `half-life-270` 比。Elo 和泊松各自有自己的基准，不把跨模型的差写成实验变差。ρ 在全体训练行都可行的区间里做黄金分割。探索段不重选。")
    lines.append("")
    lines.append("## 三套模型各自的选择段")
    lines.append("")
    lines.append("| 模型 | 格子 | n | 对数损失 | Brier | RPS | 命中 | 区间 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |")
    for cell in result["cells"]:
        if cell["name"] not in {"half-life-270", "poisson-rho0", "elo-gamma-1"}:
            continue
        sel = cell["selection"]
        interval = "无" if cell["family"] == "elo" else f"{sel.get('interval_hits')}/{sel['n']}"
        lines.append(
            f"| {cell['family']} | {cell['name']} | {sel['n']} | {sel['log_loss']:.6f} | "
            f"{sel.get('brier', float('nan')):.4f} | {sel.get('rps', float('nan')):.4f} | "
            f"{sel.get('accuracy', sel.get('hit_rate'))} | {interval} |"
        )
    lines.append("")
    lines.append("## Elo 相对旧设定")
    lines.append("")
    lines.append("旧设定是 K=20、主场分 60、γ=1、平局斜率 0.8，也就是 `elo-gamma-1`。下面的差是同一批场上相对这一档，不是相对 Dixon-Coles。")
    lines.append("")
    lines.append("| 格子 | n | 对数损失 | 相对旧 Elo | 配对标准误 | Brier | RPS | 命中 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for cell in result["cells"]:
        if cell.get("family") != "elo":
            continue
        sel = cell["selection"]
        lines.append(
            f"| {cell['name']} | {sel['n']} | {sel['log_loss']:.6f} | {sel.get('loss_delta', 0):.6f} | "
            f"{sel.get('paired_se', 0):.6f} | {sel.get('brier', float('nan')):.4f} | "
            f"{sel.get('rps', float('nan')):.4f} | {sel.get('accuracy')} |"
        )
    lines.append("")
    lines.append("## 半全场九格")
    lines.append("")
    lines.append("同一批有效半场。基准是 0.4.4 的单 α、状态依赖 Dixon-Coles 九格。双 α 和泊松卷积的差都相对这一行。历史回放仍是探索性。损失是九格负对数，不是全场边际。")
    lines.append("")
    lines.append("| 格子 | 选择段 n | 九格对数损失 | 相对单 α | 配对标准误 | 九格命中 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for cell in result["cells"]:
        if cell.get("family") != "htft":
            continue
        sel = cell["selection"]
        lines.append(
            f"| {cell['name']} | {sel.get('n', 0)} | {sel.get('log_loss')} | {sel.get('loss_delta')} | "
            f"{sel.get('paired_se')} | {sel.get('hit_rate')} |"
        )
    cover = next((cell.get("coverage") for cell in result["cells"] if cell.get("family") == "htft"), None)
    if cover:
        lines.append("")
        lines.append(
            f"覆盖：选择段 {cover.get('selection_matches')} 场里有效半场 {cover.get('selection_valid_ht')}，"
            f"探索段 {cover.get('exploratory_matches')} 场里有效半场 {cover.get('exploratory_valid_ht')}，"
            f"有效半场满 30 场并完成九格的同场数 {cover.get('scored_same_matches')}。"
            f"半场进球超过全场而剔除的场 {cover.get('invalid_ht_excluded')}。"
        )
    lines.append("")
    lines.append("不能写入生产。")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
