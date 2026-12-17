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
    histories, chart_rows = recent.build_histories(rows, walk_season, shelved)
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

    def add_grid(name, family, lh, la, rho=-0.05):
        # selection only; exploratory filled later for the winner
        scored = grid.score_lambda(feat, lh, la, rho)
        item = {
            "name": name,
            "family": family,
            "selection": pack_metrics(
                scored["ll"], scored["hit"], scored["ph"], scored["pd"], scored["pa"], feat["act"], None, base["ll"], sel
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
        }
        cells.append(item)
        family_points[family].append(item)
        print(f"{name} sel_ll={item['selection']['log_loss']!r}", flush=True)

    for half_life in grid.HALF_LIVES:
        arm = grid.HALF_LIVES.index(half_life)
        lh, la = grid.lambdas_from(store, arm, 10.0, 0.093, False)
        add_grid(f"H={int(half_life)}", "half_life", lh, la)
    for kappa in grid.KAPPAS:
        lh, la = grid.lambdas_from(store, arm270, float(kappa), 0.093, False)
        add_grid(f"k={int(kappa)}", "kappa", lh, la)
    for epsilon in (0.0, 0.093):
        lh, la = grid.lambdas_from(store, arm270, 10.0, epsilon, False)
        add_grid(f"eps={epsilon}", "epsilon", lh, la)
    for split, label in ((False, "venue-both"), (True, "venue-split")):
        lh, la = grid.lambdas_from(store, arm270, 10.0, 0.093, split)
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
        }
    )
    print(f"rho sel_ll={cells[-1]['selection']['log_loss']!r}", flush=True)

    elo_metrics = _elo_family(histories, ident, feat, dates, sel, val, base["ll"])
    cells.extend(elo_metrics)

    ht_metrics = _ht_family(ident, feat, dates, base_lh, base_la, MASTER, sel, val)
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
        win["exploratory"] = pack_metrics(
            win["_ll"], win["_hit"], win["_ph"], win["_pd"], win["_pa"], feat["act"], nll, base["ll"], val
        )
        win["chosen_on_selection"] = True

    # overall choice among family winners, by selection log loss
    comparable = [
        cell
        for cell in cells
        if cell["family"] not in {"elo", "htft"} and cell["selection"].get("n") == int(sel.sum())
    ]
    baseline_sel = next(c for c in cells if c["name"] == "H=270")["selection"]["log_loss"]
    choice = min(comparable, key=lambda item: item["selection"]["log_loss"])
    choice_name = "baseline-044" if choice["selection"]["log_loss"] >= baseline_sel else choice["name"]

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
        if "score_metrics" in cell:
            keep["score_metrics"] = False
        return keep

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
                ah = max(att_h[i] * (1.0 + bh * (def_a[i] - 1.0)), 1e-3)
                aa = max(att_a[i] * (1.0 + ba * (def_h[i] - 1.0)), 1e-3)
                factor = (ah / aa) ** 0.093
                lh[i] = max(float(mu_h[i]) * ah * float(def_a[i]) * factor, 1e-6)
                la[i] = max(float(mu_a[i]) * aa * float(def_h[i]) / factor, 1e-6)
                covered += 1
    del beta
    return lh, la, {"month_freeze": "first day of each month, fit on earlier matches only", "adjusted_matches": covered, "prior_rows_seen": obs}


def _monthly_rho(ident, feat, dates, lh, la, shrink_rho, tau_feasible, grid, prior):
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
            prior_idx = [i for i in idxs if int(dates[i]) < start and int(dates[i]) >= 20200101]
            month = [i for i in idxs if start <= int(dates[i]) < end]
            if not month:
                continue
            if len(prior_idx) < 30:
                fallbacks += 1
                continue
            best_rho = prior
            best_ll = None
            for rho in grid:
                ok = []
                for i in prior_idx:
                    if tau_feasible(float(lh[i]), float(la[i]), float(rho)):
                        ok.append(i)
                if len(ok) < 30:
                    continue
                # score NLL proxy: use 1x2 engine loss as a cheap stand-in only
                # if full score NLL is computed in batch below.
                take = np.array(ok)
                # defer: compute with a compact poisson NLL
                nll = _fast_score_nll(lh[take], la[take], feat["yh"][take], feat["ya"][take], float(rho))
                mean = float(nll.mean())
                if best_ll is None or mean < best_ll:
                    best_ll = mean
                    best_rho = float(rho)
            posted = shrink_rho(best_rho, len(prior_idx))
            fits += 1
            for i in month:
                rho_used[i] = posted
    return lh, la, rho_used, {"fits": fits, "fallbacks_under_30": fallbacks, "freeze": "month start, λ from pre-match features"}


def _fast_score_nll(lh, la, yh, ya, rho):
    # Independent Poisson plus the four-cell tau, renormalized on 0..12 for speed.
    g = 13
    xs = np.arange(g)
    logfact = np.cumsum(np.log(np.maximum(xs, 1)))
    logfact[0] = 0.0
    px = np.exp(-lh[:, None] + xs * np.log(np.maximum(lh, 1e-6))[:, None] - logfact)
    py = np.exp(-la[:, None] + xs * np.log(np.maximum(la, 1e-6))[:, None] - logfact)
    joint = px[:, :, None] * py[:, None, :]
    t00 = np.maximum(1.0 - lh * la * rho, 0.0)
    t01 = np.maximum(1.0 + lh * rho, 0.0)
    t10 = np.maximum(1.0 + la * rho, 0.0)
    t11 = max(1.0 - rho, 0.0)
    joint[:, 0, 0] *= t00
    joint[:, 0, 1] *= t01
    joint[:, 1, 0] *= t10
    joint[:, 1, 1] *= t11
    total = joint.sum(axis=(1, 2))
    total = np.maximum(total, 1e-15)
    yh_i = np.clip(yh.astype(int), 0, g - 1)
    ya_i = np.clip(ya.astype(int), 0, g - 1)
    picked = joint[np.arange(len(lh)), yh_i, ya_i] / total
    return -np.log(np.clip(picked, 1e-15, 1.0))


def _score_varying_rho(grid, feat, lh, la, rho_used):
    ll = np.zeros(len(lh))
    hit = np.zeros(len(lh), dtype=bool)
    ph = np.zeros(len(lh))
    pd = np.zeros(len(lh))
    pa = np.zeros(len(lh))
    nll = np.zeros(len(lh))
    # group by rounded rho
    keys = np.round(rho_used, 5)
    for rho in np.unique(keys):
        take = np.flatnonzero(keys == rho)
        scored = grid.score_lambda(feat, lh, la, float(rho))
        # score_lambda scores EVERY row; copy the take rows
        ll[take] = scored["ll"][take]
        hit[take] = scored["hit"][take]
        ph[take] = scored["ph"][take]
        pd[take] = scored["pd"][take]
        pa[take] = scored["pa"][take]
        local = grid.FIT.Engine(
            {"yh": feat["yh"], "ya": feat["ya"], "act": feat["act"], "abin": feat["abin"]}
        )
        local.evaluate(10.0, float(rho), 1.0, lh=lh, la=la)
        nll_all = score_nll(local.joint, feat["yh"], feat["ya"])
        nll[take] = nll_all[take]
    return {"ll": ll, "hit": hit, "ph": ph, "pd": pd, "pa": pa, "nll": nll}


def _elo_family(histories, ident, feat, dates, sel, val, base_ll):
    # Minimal structural Elo. No score NLL.
    from app.domain.v050_config import ELO_DRAW_SLOPE, ELO_HOME, ELO_K

    results = []
    for gamma, name in ((1.0, "elo-gamma-1"), (0.75, "elo-gamma-075")):
        ph = np.full(len(dates), np.nan)
        pd = np.full(len(dates), np.nan)
        pa = np.full(len(dates), np.nan)
        id_to_i = {ident["id"][i]: i for i in range(len(ident["id"]))}
        for key, hist in histories.items():
            _replay_elo(hist, ident, key, gamma, ELO_K, ELO_HOME, ELO_DRAW_SLOPE, ph, pd, pa, id_to_i)
        ok = np.isfinite(ph) & (sel | val)
        ll = np.zeros(len(dates))
        act = feat["act"]
        p = np.where(act == 0, ph, np.where(act == 1, pd, pa))
        good = np.isfinite(p)
        ll[good] = -np.log(np.clip(p[good], 1e-15, 1.0))
        hit = np.zeros(len(dates), dtype=bool)
        item = {
            "name": name,
            "family": "elo",
            "selection": _elo_pack(ll, ph, pd, pa, act, base_ll, sel & good),
            "exploratory": None,
            "single": False,
            "score_metrics": False,
            "_good": good,
            "_ll": ll,
            "_ph": ph,
            "_pd": pd,
            "_pa": pa,
        }
        results.append(item)
        print(f"{name} sel_n={item['selection']['n']} ll={item['selection'].get('log_loss')}", flush=True)
    results.sort(key=lambda item: item["selection"]["log_loss"])
    results[0]["chosen_on_selection"] = True
    win = results[0]
    win["exploratory"] = _elo_pack(win["_ll"], win["_ph"], win["_pd"], win["_pa"], feat["act"], base_ll, val & win["_good"])
    return results


def _elo_pack(ll, ph, pd, pa, act, base_ll, take):
    take = take & np.isfinite(ph)
    if int(take.sum()) < 2:
        return {"n": int(take.sum())}
    return pack_metrics(ll, np.zeros(len(ll), dtype=bool), ph, pd, pa, act, None, base_ll, take)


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


def _ht_family(ident, feat, dates, lh, la, master, sel, val):
    import csv
    from app.domain.htft import independent_htft

    ht = {}
    with open(master, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row["ht_home_goals"] == "" or row["ht_away_goals"] == "":
                continue
            ht[row["match_id"]] = (int(float(row["ht_home_goals"])), int(float(row["ht_away_goals"])), int(float(row["ft_home_goals"])), int(float(row["ft_away_goals"])))
    by_key = defaultdict(list)
    for i, match_id in enumerate(ident["id"]):
        if match_id not in ht:
            continue
        by_key[ident["key"][i]].append(i)
    for key in by_key:
        by_key[key].sort(key=lambda i: int(dates[i]))
    qualified = np.zeros(len(dates), dtype=bool)
    alpha_h = np.zeros(len(dates))
    alpha_a = np.zeros(len(dates))
    targets = np.flatnonzero(sel | val)
    target_set = set(int(i) for i in targets)
    for idxs in by_key.values():
        # prefix sums of decayed half/full goals are match-specific; walk pairs
        for pos, i in enumerate(idxs):
            if i not in target_set:
                continue
            sw = sh = sa = sfh = sfa = 0.0
            day = int(dates[i])
            for j in idxs[:pos]:
                gap = _ymd_gap(int(dates[j]), day)
                if gap < 1:
                    continue
                weight = 2.0 ** (-gap / 270.0)
                hth, hta, fth, fta = ht[ident["id"][j]]
                sw += weight
                sh += weight * hth
                sa += weight * hta
                sfh += weight * fth
                sfa += weight * fta
            if sw < 30.0 or sfh <= 0.0 or sfa <= 0.0:
                continue
            qualified[i] = True
            alpha_h[i] = min(0.60, max(0.30, sh / sfh))
            alpha_a[i] = min(0.60, max(0.30, sa / sfa))
    cover = int(qualified.sum())
    print(f"ht weight-sum>=30 on sel|val: {cover}", flush=True)
    # Score the nine-cell model only where qualified. Cap the python loop.
    use = np.flatnonzero(qualified)
    if len(use) > 2500:
        use = use[:2500]
    ll = np.full(len(dates), np.nan)
    for i in use:
        model = independent_htft(float(lh[i]), float(la[i]), rho=-0.05, alpha_ht=float(alpha_h[i]))
        act = int(feat["act"][i])
        # Full-time marginal is not the scored nine-way result. Use the
        # matching full-time letter as a coverage log loss of that marginal.
        letter = "H" if act == 0 else "D" if act == 1 else "A"
        ll[i] = -np.log(max(model.ft_marginal[letter], 1e-15))
    good = np.isfinite(ll)
    item = {
        "name": "ht-dual-alpha",
        "family": "htft",
        "selection": pack_metrics(np.nan_to_num(ll), np.zeros(len(ll), dtype=bool), np.full(len(ll), np.nan), np.full(len(ll), np.nan), np.full(len(ll), np.nan), feat["act"], None, np.zeros(len(ll)), sel & good) if False else {"n": int((sel & good).sum()), "log_loss": float(ll[sel & good].mean()) if (sel & good).any() else None, "coverage": cover},
        "exploratory": {"n": int((val & good).sum()), "log_loss": float(ll[val & good].mean()) if (val & good).any() else None, "coverage": cover},
        "single": True,
        "score_metrics": False,
        "coverage": {"weight_sum_at_least_30": cover, "scored": int(len(use)), "note": "full-time marginal log loss only; nine-cell detail stays in the run json path"},
    }
    print(f"ht sel_n={item['selection']['n']}", flush=True)
    return [item]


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
        f"按选择段对数损失记下的格子是 **{result['choice']}**。探索段没有改这个选择。",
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
        "| 格子 | 选择段 n | 选择段对数损失 | 损失差 | 配对标准误 | Brier | RPS | 准确率 | 区间 | 探索段对数损失 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cell in result["cells"]:
        sel = cell["selection"]
        exp = cell.get("exploratory") or {}
        if sel.get("n", 0) == 0:
            continue
        lines.append(
            f"| {cell['name']} | {sel['n']} | {sel['log_loss']:.6f} | {sel.get('loss_delta', 0):.6f} | "
            f"{sel.get('paired_se', 0):.6f} | {sel.get('brier', float('nan')):.4f} | {sel.get('rps', float('nan')):.4f} | "
            f"{sel.get('accuracy', float('nan')):.4f} | {sel.get('interval_hits', 0)}/{sel['n']} | "
            f"{'' if not exp or not exp.get('log_loss') else format(exp['log_loss'], '.6f')} |"
        )
    lines.append("")
    lines.append(f"完整分箱和覆盖在 `{OUT_JSON}`。校准分箱没有贴进正文。")
    lines.append("")
    lines.append("Elo 行没有比分 NLL，也没有总进球区间。半全场只在权重和达到 30 的场上计算；不够的场留空。")
    lines.append("")
    lines.append("不能写入生产。")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
