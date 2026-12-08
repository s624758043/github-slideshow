"""Model-maximum plan exit.

Direction comes only from model probabilities. Decimal odds / SP are copied
through as reference after the selection is fixed; they never choose a side.

Score lines list scenario candidates beside the Poisson-grid mode. Scenario
text does not replace or rescale Poisson, Elo, or Dixon-Coles numbers.

Half-time/full-time is emitted only when a distribution is supplied and the
status is not NOT_AVAILABLE. It is never inferred from the 1X2 margin.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

PLAN_ALGORITHM = "MODEL_MAX_PROB_V1"
IGNORED_SOURCES = frozenset(
    {"market", "sp", "odds", "de_vig", "market_de_vig", "jc_sp", "implied"}
)
SOURCE_PRIORITY = ("poisson", "dixon_coles", "elo", "model")
PLAY_TIEBREAK = ("1x2", "htft", "total_goals", "correct_score")
SOURCE_LABELS = {
    "poisson": "泊松",
    "dixon_coles": "Dixon-Coles",
    "elo": "Elo",
    "model": "模型",
}
PLAY_LABELS = {
    "1x2": "胜平负",
    "htft": "半全场",
    "total_goals": "总进球",
    "correct_score": "比分",
}
SEL_1X2 = {"H": "主胜", "D": "平", "A": "客胜"}
HTFT_LABELS = {
    "HH": "胜胜",
    "HD": "胜平",
    "HA": "胜负",
    "DH": "平胜",
    "DD": "平平",
    "DA": "平负",
    "AH": "负胜",
    "AD": "负平",
    "AA": "负负",
}
_SLATE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


class SlateError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def slate_file(bundle_dir: Path, slate_name: str) -> Path:
    if not _SLATE_NAME.match(slate_name or ""):
        raise SlateError("BAD_SLATE", "slate_name 只能含字母、数字、下划线和连字符")
    return bundle_dir / "data" / "imports" / "live" / slate_name / "model_slate.json"


def load_model_slate(bundle_dir: Path, slate_name: str) -> dict[str, Any]:
    path = slate_file(bundle_dir, slate_name)
    if not path.is_file():
        raise SlateError("SLATE_NOT_FOUND", f"找不到模型快照 {slate_name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SlateError("BAD_SLATE", f"模型快照无法解析: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("matches"), list):
        raise SlateError("BAD_SLATE", "模型快照需要 matches 列表")
    data.setdefault("slate_id", slate_name)
    return data


def slate_from_single_modes(single_modes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Turn stored mode blocks into plan rows. Odds stay in sp_reference only."""
    rows: list[dict[str, Any]] = []
    for row in single_modes:
        plays = row.get("plays") or {}
        item: dict[str, Any] = {
            "match_id": row.get("match_id"),
            "jc_match_no": row.get("jc_match_no"),
            "home_team": row.get("home_team"),
            "away_team": row.get("away_team"),
            "kickoff_at": row.get("kickoff_at"),
            "league": row.get("league"),
            "kickoff_beijing": row.get("kickoff_beijing"),
        }
        ox = plays.get("1x2") or {}
        if ox.get("available") and ox.get("selection_key") is not None:
            item["one_x_two"] = {str(ox["selection_key"]): ox.get("model_prob")}
            if ox.get("odds_decimal") is not None:
                item["sp_reference"] = {"1x2": {str(ox["selection_key"]): ox["odds_decimal"]}}
        tg = plays.get("total_goals") or {}
        if tg.get("available") and tg.get("selection_key") is not None:
            item["total_goals"] = {str(tg["selection_key"]): tg.get("model_prob")}
        cs = plays.get("correct_score") or {}
        if cs.get("available") and cs.get("selection_key") is not None:
            item["correct_score_poisson"] = {str(cs["selection_key"]): cs.get("model_prob")}
        if row.get("lambda_home") is not None and row.get("lambda_away") is not None:
            item["lambda_home"] = row.get("lambda_home")
            item["lambda_away"] = row.get("lambda_away")
        if isinstance(row.get("published"), Mapping):
            item["published"] = row.get("published")
        ht = plays.get("htft") or {}
        if ht.get("available") and ht.get("selection_key") is not None:
            item["htft"] = {str(ht["selection_key"]): ht.get("model_prob")}
            item["htft_status"] = "OK"
        else:
            item["htft_status"] = ht.get("code") or "NOT_AVAILABLE"
            item["htft_reason"] = ht.get("reason") or "半全场无模型"
        rows.append(item)
    return rows


def _board_score_text(view: Mapping[str, Any]) -> str:
    cells = view.get("top_cells") or []
    listed = "、".join(
        f"{cell['score']} {_pct(cell.get('probability'))}" for cell in cells[:8]
    )
    max_cell = view.get("max_cell") or {}
    second = view.get("second_cell") or {}
    gap = view.get("gap_percentage_points")
    gap_txt = "—" if gap is None else f"{float(gap):.2f} 个百分点"
    return (
        f"最大格 {max_cell.get('score')} {_pct(max_cell.get('probability'))}"
        f"（次格 {second.get('score')} {_pct(second.get('probability'))}，差 {gap_txt}）"
        f"；{listed}"
    )


def _board_totals_text(view: Mapping[str, Any], other: Optional[Mapping[str, Any]] = None) -> str:
    totals = view.get("total_goals") or {}
    buckets = totals.get("p") or {}
    line = "/".join(_pct(buckets.get(key)) for key in ("0", "1", "2", "3", "4", "5+"))
    bands = (
        f"0–1 {_pct(totals.get('band_0_1'))} / 2–3 {_pct(totals.get('band_2_3'))} / "
        f"4+ {_pct(totals.get('band_4_plus'))}"
    )
    text = (
        f"P(0)…P(5+) {line}。{bands}。"
        f"期望 {float(totals.get('expectation')):.2f}。众数 {totals.get('mode')}。"
    )
    if other:
        tail = (other.get("total_goals") or {}).get("band_4_plus")
        text += (
            f"负二项最大格 {((other.get('max_cell') or {}).get('score'))} "
            f"{_pct((other.get('max_cell') or {}).get('probability'))}，"
            f"4+ {_pct(tail)}，不替换泊松。"
        )
    return text


def _pct(p: Optional[float]) -> str:
    if p is None:
        return "—"
    return f"{float(p) * 100:.1f}%"


def _argmax(probs: Mapping[str, Any]) -> Optional[tuple[str, float]]:
    usable: list[tuple[str, float]] = []
    for key, raw in probs.items():
        if raw is None:
            continue
        try:
            usable.append((str(key), float(raw)))
        except (TypeError, ValueError):
            continue
    if not usable:
        return None
    usable.sort(key=lambda kv: (-kv[1], kv[0]))
    return usable[0]


def _label(play: str, key: str) -> str:
    if play == "1x2":
        return SEL_1X2.get(key, key)
    if play == "htft":
        return HTFT_LABELS.get(key, key)
    return key


def _best_1x2(match: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    sources = match.get("model_sources") or {}
    candidates: list[tuple[str, str, float]] = []
    if isinstance(sources, Mapping):
        for name, probs in sources.items():
            if name in IGNORED_SOURCES or not isinstance(probs, Mapping):
                continue
            top = _argmax(probs)
            if top:
                candidates.append((str(name), top[0], top[1]))
    if not candidates and isinstance(match.get("one_x_two"), Mapping):
        top = _argmax(match["one_x_two"])
        if top:
            candidates.append(("model", top[0], top[1]))
    if not candidates:
        return None

    def sort_key(item: tuple[str, str, float]) -> tuple:
        name, key, prob = item
        try:
            pri = SOURCE_PRIORITY.index(name)
        except ValueError:
            pri = len(SOURCE_PRIORITY)
        return (-prob, pri, name, key)

    candidates.sort(key=sort_key)
    name, key, prob = candidates[0]
    others = [
        {
            "source": n,
            "source_label": SOURCE_LABELS.get(n, n),
            "selection_key": k,
            "selection_label": _label("1x2", k),
            "model_prob": pr,
        }
        for n, k, pr in candidates[1:]
    ]
    return {
        "available": True,
        "play_type": "1x2",
        "play_label": "胜平负",
        "selection_key": key,
        "selection_label": _label("1x2", key),
        "model_prob": prob,
        "prob_source": name,
        "prob_source_label": SOURCE_LABELS.get(name, name),
        "mark": "RESEARCH",
        "others": others,
        "models_disagree": len({c[1] for c in candidates}) > 1,
    }


def _htft_block(match: Mapping[str, Any]) -> dict[str, Any]:
    status = str(match.get("htft_status") or "").upper()
    reason = match.get("htft_reason") or "半全场无模型，不用胜平负反推"
    probs = match.get("htft") if isinstance(match.get("htft"), Mapping) else {}
    if status in {"NOT_AVAILABLE", "NO_PROBABILITY"} or not probs:
        return {
            "available": False,
            "play_type": "htft",
            "play_label": "半全场",
            "code": "NOT_AVAILABLE" if status != "NO_PROBABILITY" else "NO_PROBABILITY",
            "reason": reason if status or not probs else "无半全场分布，不用胜平负反推",
        }
    top = _argmax(probs)
    if top is None:
        return {
            "available": False,
            "play_type": "htft",
            "play_label": "半全场",
            "code": "NOT_AVAILABLE",
            "reason": "无半全场分布，不用胜平负反推",
        }
    return {
        "available": True,
        "play_type": "htft",
        "play_label": "半全场",
        "selection_key": top[0],
        "selection_label": _label("htft", top[0]),
        "model_prob": top[1],
        "prob_source": "htft_model",
        "prob_source_label": "半全场模型",
        "mark": "RESEARCH",
    }


def _totals_block(match: Mapping[str, Any]) -> dict[str, Any]:
    probs = match.get("total_goals") if isinstance(match.get("total_goals"), Mapping) else {}
    top = _argmax(probs) if probs else None
    if top is None:
        return {
            "available": False,
            "play_type": "total_goals",
            "play_label": "总进球",
            "code": "NO_PROBABILITY",
            "reason": "无总进球分布",
        }
    return {
        "available": True,
        "play_type": "total_goals",
        "play_label": "总进球",
        "selection_key": top[0],
        "selection_label": top[0],
        "model_prob": top[1],
        "prob_source": "poisson_grid",
        "prob_source_label": "泊松格子",
        "mark": "RESEARCH",
        "distribution": (match.get("published") or {}).get("poisson", {}).get("total_goals"),
    }


def _score_block(match: Mapping[str, Any]) -> dict[str, Any]:
    cells = (
        match.get("correct_score_poisson")
        if isinstance(match.get("correct_score_poisson"), Mapping)
        else {}
    )
    poisson_probs = {str(k): float(v) for k, v in cells.items() if v is not None}
    mode = _argmax(poisson_probs) if poisson_probs else None
    scenarios_in = match.get("score_scenarios") or []
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in scenarios_in:
        if not isinstance(raw, Mapping) or not raw.get("score"):
            continue
        key = str(raw["score"])
        if key in poisson_probs:
            prob = poisson_probs[key]
        elif raw.get("cell_prob") is not None:
            prob = float(raw["cell_prob"])
        else:
            continue
        origin = "情景+泊松格子" if mode and key == mode[0] else "情景"
        items.append(
            {
                "selection_key": key,
                "selection_label": key,
                "model_prob": prob,
                "source": "scenario+poisson_grid" if origin == "情景+泊松格子" else "scenario",
                "origin": origin,
                "why": raw.get("why") or "",
                "mark": "情景",
            }
        )
        seen.add(key)
    poisson_item = None
    if mode is not None:
        poisson_item = {
            "selection_key": mode[0],
            "selection_label": mode[0],
            "model_prob": mode[1],
            "source": "poisson_grid",
            "origin": "泊松格子",
            "mark": "RESEARCH",
        }
        if mode[0] not in seen:
            items.append({**poisson_item, "why": "未改 λ 的泊松最大格"})
    published = match.get("published") if isinstance(match.get("published"), Mapping) else None
    return {
        "available": mode is not None or bool(items) or bool(published),
        "play_type": "correct_score",
        "play_label": "比分",
        "items": items,
        "poisson_mode": poisson_item,
        "scenarios": [it for it in items if it["source"] != "poisson_grid"],
        "published": published,
        "max_cell_is_not_a_recommendation": True if published else None,
    }


def _sp_for(match: Mapping[str, Any], play: str, key: str) -> Optional[float]:
    ref = match.get("sp_reference")
    if not isinstance(ref, Mapping):
        return None
    block = ref.get(play)
    if not isinstance(block, Mapping) or block.get(key) is None:
        return None
    try:
        return float(block[key])
    except (TypeError, ValueError):
        return None


def _option_from(block: Mapping[str, Any], *, score_mode: bool = False) -> Optional[dict[str, Any]]:
    if score_mode:
        mode = block.get("poisson_mode")
        if not mode:
            return None
        return {
            "play_type": "correct_score",
            "play_label": "比分",
            "selection_key": mode["selection_key"],
            "selection_label": mode["selection_label"],
            "model_prob": mode["model_prob"],
            "prob_source": "poisson_grid",
            "prob_source_label": "泊松格子",
            "mark": "RESEARCH",
        }
    if not block.get("available"):
        return None
    return {
        "play_type": block["play_type"],
        "play_label": block["play_label"],
        "selection_key": block["selection_key"],
        "selection_label": block["selection_label"],
        "model_prob": block["model_prob"],
        "prob_source": block.get("prob_source"),
        "prob_source_label": block.get("prob_source_label"),
        "mark": block.get("mark") or "RESEARCH",
    }


def _share_markdown(rows: Sequence[Mapping[str, Any]], combo: Mapping[str, Any], version: str) -> str:
    lines = [
        "| 编号 | 对阵 | 开球(北京) | 胜平负 | 半全场 | 比分情景 | 泊松格子 | 总进球 | 本场最大项 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            "| {jc} | {match} | {ko} | {ox} | {ht} | {sc} | {po} | {tg} | {best} |".format(
                jc=row["jc_match_no"],
                match=row["match"],
                ko=row["kickoff_beijing"],
                ox=row["one_x_two"],
                ht=row["htft"],
                sc=row["score_scenarios"],
                po=row["score_poisson"],
                tg=row["total_goals"],
                best=row["best_leg"],
            )
        )
    lines.append("")
    prob = combo.get("combined_model_prob")
    pct_combo = "—" if prob is None else f"{float(prob) * 100:.2f}%"
    lines.append(
        f"最佳搭配 {version} · RESEARCH · 模型最大概率 · 不看盘口 · 合计 {pct_combo}"
    )
    for leg in combo.get("legs") or []:
        lines.append(
            "- {no} {home} vs {away} · {play} {sel} {prob} · {src}".format(
                no=leg["jc_match_no"],
                home=leg["home_team"],
                away=leg["away_team"],
                play=leg["play_label"],
                sel=leg["selection_label"],
                prob=_pct(leg["model_prob"]),
                src=leg.get("prob_source_label") or leg.get("mark") or "RESEARCH",
            )
        )
    return "\n".join(lines)


def build_model_max_plan(
    matches: Sequence[Mapping[str, Any]],
    *,
    plan_version: str = PLAN_ALGORITHM,
    slate_id: Optional[str] = None,
    source: Optional[str] = None,
) -> dict[str, Any]:
    """One leg per match: the highest model probability among 1X2, HTFT, totals, score mode."""
    built: list[dict[str, Any]] = []
    legs: list[dict[str, Any]] = []
    share_rows: list[dict[str, str]] = []

    for match in matches:
        ox = _best_1x2(match)
        ht = _htft_block(match)
        tg = _totals_block(match)
        score = _score_block(match)
        options = [
            opt
            for opt in (
                _option_from(ox) if ox else None,
                _option_from(ht),
                _option_from(tg),
                _option_from(score, score_mode=True),
            )
            if opt is not None
        ]
        options.sort(
            key=lambda opt: (
                -float(opt["model_prob"]),
                PLAY_TIEBREAK.index(opt["play_type"]),
            )
        )
        best = options[0] if options else None
        home = match.get("home_team") or ""
        away = match.get("away_team") or ""
        no = match.get("jc_match_no") or ""
        if best is not None:
            ref = _sp_for(match, best["play_type"], str(best["selection_key"]))
            leg = {
                "match_id": match.get("match_id"),
                "jc_match_no": no,
                "home_team": home,
                "away_team": away,
                "kickoff_at": match.get("kickoff_at"),
                "league": match.get("league"),
                **best,
                "sp_reference": ref,
                "sp_role": "对照" if ref is not None else None,
            }
            legs.append(leg)

        scenario_txt = "、".join(
            f"{it['selection_key']} {_pct(it['model_prob'])}（{it['origin']}）"
            for it in score.get("scenarios") or []
        ) or "—"
        published = match.get("published") if isinstance(match.get("published"), Mapping) else None
        poisson = score.get("poisson_mode")
        if published and isinstance(published.get("poisson"), Mapping):
            poisson_txt = _board_score_text(published["poisson"])
            tg_txt = _board_totals_text(
                published["poisson"],
                published.get("negative_binomial") if isinstance(published.get("negative_binomial"), Mapping) else None,
            )
        else:
            poisson_txt = (
                f"{poisson['selection_key']} {_pct(poisson['model_prob'])}（最大格）" if poisson else "—"
            )
            tg_txt = f"{tg['selection_label']} {_pct(tg['model_prob'])}（最大格）" if tg.get("available") else "—"
        if ox:
            ox_txt = f"{ox['selection_label']} {_pct(ox['model_prob'])} · {ox['prob_source_label']}"
            if ox["others"]:
                extra = "；".join(
                    f"{o['source_label']}{o['selection_label']} {_pct(o['model_prob'])}" for o in ox["others"]
                )
                ox_txt = f"{ox_txt}（{extra}）"
        else:
            ox_txt = "—"
        ht_txt = (
            f"{ht['selection_label']} {_pct(ht['model_prob'])}"
            if ht.get("available")
            else "NOT_AVAILABLE"
        )
        best_txt = (
            f"{best['play_label']} {best['selection_label']} {_pct(best['model_prob'])}" if best else "—"
        )
        share_rows.append(
            {
                "jc_match_no": str(no),
                "match": f"{home} vs {away}".strip(),
                "kickoff_beijing": str(match.get("kickoff_beijing") or "—"),
                "one_x_two": ox_txt,
                "htft": ht_txt,
                "score_scenarios": scenario_txt,
                "score_poisson": poisson_txt,
                "total_goals": tg_txt,
                "best_leg": best_txt,
            }
        )
        built.append(
            {
                "match_id": match.get("match_id"),
                "jc_match_no": no,
                "home_team": home,
                "away_team": away,
                "kickoff_at": match.get("kickoff_at"),
                "kickoff_beijing": match.get("kickoff_beijing"),
                "league": match.get("league"),
                "plays": {
                    "1x2": ox
                    or {
                        "available": False,
                        "code": "NO_PROBABILITY",
                        "reason": "无模型胜平负",
                    },
                    "htft": ht,
                    "total_goals": tg,
                    "correct_score": score,
                },
                "best_leg": best,
                "sp_reference": match.get("sp_reference"),
                "sp_role": "对照",
            }
        )

    combined = 1.0
    for leg in legs:
        combined *= float(leg["model_prob"])
    combo = {
        "ok": bool(legs),
        "mode": "max_prob",
        "direction": "model_only",
        "uses_odds": False,
        "research_only": True,
        "mark": "RESEARCH",
        "combined_model_prob": round(combined, 8) if legs else None,
        "legs": legs,
        "notes": [
            "每场在胜平负、半全场、总进球最大格、比分最大格里取模型概率最大的一项，玩法可以不同。",
            "盘口与 SP 不参与选择，只在已选出的项上留对照。",
            "比分输出是整张分布里概率最高的若干格。最大格不是推荐比分。负二项不替换泊松概率。",
        ],
    }
    version = plan_version or PLAN_ALGORITHM
    notes = [
        "RESEARCH：方向只取模型概率最大项。盘口与 SP 只作对照，不参与选择。",
        "比分项列出整张分布里概率最高的若干格，并标明最大格和次格差几个百分点。最大格不是推荐比分。情景不改泊松概率。",
        "半全场仅在有分布且通过门禁时出现，否则 NOT_AVAILABLE，不用胜平负反推。",
        "最佳搭配是上述最大概率组合，可以跨胜平负、半全场、比分、总进球。",
    ]
    return {
        "plan_version": version,
        "algorithm": PLAN_ALGORITHM,
        "slate_id": slate_id,
        "source": source,
        "exit": "model_max_prob",
        "research_only": True,
        "direction": "model_only",
        "uses_odds": False,
        "matches": built,
        "best_combo": combo,
        "rows": share_rows,
        "share_markdown": _share_markdown(share_rows, combo, version),
        "notes": notes,
    }
