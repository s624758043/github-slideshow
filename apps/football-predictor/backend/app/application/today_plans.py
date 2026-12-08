"""Research-only 「今日方案」: single modes + research EV parlays + max-prob combos.

Never invents SP. Missing SP legs stay in max-prob output with missing_sp=true.
Formal value gates are not bypassed for actionable conclusions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier, MarketType
from app.application.evaluate_value import PLAY_TYPES
from app.application.model_max_plan import (
    PLAN_ALGORITHM,
    build_model_max_plan,
    slate_from_single_modes,
)
from app.application.parlay_service import ParlayService
from app.application.predict import PredictMatch, PredictionOutput
from app.infrastructure import models as m

RESEARCH_ONLY = "RESEARCH_ONLY"
PLAY_LABELS = {
    "1x2": "胜平负",
    "handicap": "让球",
    "total_goals": "总进球",
    "correct_score": "比分",
    "htft": "半全场",
}
SEL_LABELS = {
    "H": "主胜",
    "D": "平",
    "A": "客胜",
}


@dataclass
class TodayPlansResult:
    code: str
    message: str
    research_only: bool
    generated_at: str
    kickoff_policy: str
    matches: list[dict[str, Any]]
    single_modes: list[dict[str, Any]]
    research_parlays: dict[str, Any]
    max_prob_combos: dict[str, Any]
    notes: list[str] = field(default_factory=list)
    missing_sp_summary: list[str] = field(default_factory=list)
    plan_version: str = PLAN_ALGORITHM
    exit: str = "model_max_prob"
    model_max_plan: dict[str, Any] = field(default_factory=dict)
    slate_id: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_kickoff(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _argmax(probs: dict[str, float]) -> tuple[str, float]:
    key = max(probs, key=lambda k: float(probs[k]))
    return key, float(probs[key])


class TodayPlansService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def generate(
        self,
        *,
        match_ids: Optional[Sequence[int]] = None,
        include_kicked_off: bool = False,
        parlay_types: Sequence[str] = ("2x1", "3x1", "6x1"),
        research_min_ev: float = -1.0,
        now: Optional[datetime] = None,
        model_slate: Optional[dict[str, Any]] = None,
    ) -> TodayPlansResult:
        now = now or datetime.now(timezone.utc)
        notes = [
            "研究用方案（RESEARCH_ONLY）：预测结果 + 组合对照，非正式价值结论",
            "不写稳胆/购买金额；正式价值门槛仍挡 research_only",
            "最大概率组合：各玩法取模型概率最大选项；无比分/总球 SP 仍可出研究组合并标缺 SP",
            "半全场仅在有模型先验时出现；缺 SP 不造赔率",
            "晚场未开球优先入串；已开球默认排除（可在结果中标出）",
            "方案版本走模型最大概率出口：不看盘口，SP 只作对照",
        ]

        matches = self._load_matches(match_ids)
        match_rows: list[dict[str, Any]] = []
        eligible_ids: list[int] = []
        pred_cache: dict[int, PredictionOutput] = {}
        single_modes: list[dict[str, Any]] = []
        missing_summary: list[str] = []

        for match in matches:
            ko = _parse_kickoff(match.kickoff_at)
            kicked = bool(ko and ko <= now)
            home = self.session.get(m.Team, match.home_team_id)
            away = self.session.get(m.Team, match.away_team_id)
            pred = PredictMatch(self.session).predict(
                match.id, sandbox=match.data_tier == DataTier.SIMULATED.value
            )
            pred_cache[match.id] = pred
            mode_block, miss = self._modes_for_match(match, pred)
            if miss:
                missing_summary.extend(miss)
            row = {
                "match_id": match.id,
                "jc_match_no": match.jc_match_no,
                "kickoff_at": match.kickoff_at,
                "home_team": home.name if home else str(match.home_team_id),
                "away_team": away.name if away else str(match.away_team_id),
                "kicked_off": kicked,
                "research_only": True,
                "missing_sp_plays": [
                    pt for pt, block in mode_block.items() if block.get("missing_sp")
                ],
                "htft_available": bool(
                    (mode_block.get("htft") or {}).get("available")
                ),
            }
            match_rows.append(row)
            single_modes.append(
                {
                    **row,
                    "lambda_home": pred.lambda_home,
                    "lambda_away": pred.lambda_away,
                    "published": pred.published,
                    "plays": mode_block,
                }
            )
            if kicked and not include_kicked_off:
                continue
            if match.data_tier == DataTier.SIMULATED.value:
                continue
            eligible_ids.append(match.id)

        # Late unstarted first for combo construction
        eligible_sorted = sorted(
            eligible_ids,
            key=lambda mid: self.session.get(m.Match, mid).kickoff_at or "",
            reverse=True,
        )

        research = ParlayService(self.session).generate_from_matches(
            eligible_sorted,
            market_type="jc_sp",
            parlay_types=tuple(parlay_types),  # type: ignore[arg-type]
            min_ev=research_min_ev,
            persist=False,
            research_mode=True,
        )

        max_prob = self._max_prob_combos(
            eligible_sorted, pred_cache, single_modes, sizes=[int(p[0]) for p in parlay_types]
        )

        if model_slate is not None:
            model_plan = build_model_max_plan(
                model_slate.get("matches") or [],
                plan_version=str(model_slate.get("plan_version") or PLAN_ALGORITHM),
                slate_id=model_slate.get("slate_id"),
                source=model_slate.get("source"),
            )
        else:
            model_plan = build_model_max_plan(
                slate_from_single_modes(single_modes),
                plan_version=PLAN_ALGORITHM,
            )
        research_empty = not (research.plans or [])
        if research_empty:
            notes.append(
                "研究门没有组成方案，已改走模型最大概率出口：方向只看模型概率，盘口只作对照。"
            )
        message = "今日研究方案已生成（含最大概率组合）"
        if model_slate is not None or research_empty:
            message = "今日方案走模型最大概率出口（方向不看盘口；研究门挡空时仍给出结果）"

        return TodayPlansResult(
            code=RESEARCH_ONLY,
            message=message,
            research_only=True,
            generated_at=now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            kickoff_policy="exclude_kicked_off" if not include_kicked_off else "include_kicked_off_marked",
            matches=match_rows,
            single_modes=single_modes,
            research_parlays=research.as_dict(),
            max_prob_combos=max_prob,
            notes=notes,
            missing_sp_summary=sorted(set(missing_summary)),
            plan_version=model_plan["plan_version"],
            exit="model_max_prob",
            model_max_plan=model_plan,
            slate_id=model_plan.get("slate_id"),
        )

    def _load_matches(self, match_ids: Optional[Sequence[int]]) -> list[m.Match]:
        if match_ids:
            rows = [self.session.get(m.Match, mid) for mid in match_ids]
            return [r for r in rows if r is not None]
        return list(
            self.session.scalars(
                select(m.Match).where(m.Match.jc_match_no.is_not(None)).order_by(m.Match.kickoff_at)
            ).all()
        )

    def _modes_for_match(
        self, match: m.Match, pred: PredictionOutput
    ) -> tuple[dict[str, Any], list[str]]:
        out: dict[str, Any] = {}
        missing: list[str] = []
        label = match.jc_match_no or str(match.id)
        for pt in PLAY_TYPES:
            probs = pred.market_probs(pt)
            if probs is None:
                if pt == "htft":
                    out[pt] = {
                        "available": False,
                        "code": "NOT_AVAILABLE",
                        "reason": pred.htft_reason or "半全场无模型",
                    }
                else:
                    out[pt] = {
                        "available": False,
                        "code": pred.probability_status,
                        "reason": pred.probability_reason,
                    }
                continue
            sel, p = _argmax(probs)
            odds = self._lookup_odds(match.id, pt, sel, pred.handicap_line)
            miss = odds is None
            if miss:
                missing.append(f"{label} {PLAY_LABELS.get(pt, pt)} 缺 SP（分布最大格 {sel}，不是推荐项）")
            out[pt] = {
                "available": True,
                "selection_key": sel,
                "selection_label": SEL_LABELS.get(sel, sel),
                "model_prob": round(p, 6),
                "odds_decimal": odds,
                "missing_sp": miss,
                "handicap_line": pred.handicap_line if pt == "handicap" else None,
            }
        return out, missing

    def _lookup_odds(
        self, match_id: int, play_type: str, selection_key: str, handicap_line: Optional[float]
    ) -> Optional[float]:
        q = select(m.Odds).where(
            m.Odds.match_id == match_id,
            m.Odds.market_type == MarketType.JC_SP.value,
            m.Odds.play_type == play_type,
            m.Odds.selection_key == selection_key,
        )
        if play_type == "handicap" and handicap_line is not None:
            q = q.where(m.Odds.handicap_line == handicap_line)
        row = self.session.scalar(q.order_by(m.Odds.collected_at.desc()).limit(1))
        if row is None:
            return None
        return float(row.odds_decimal)

    def _max_prob_combos(
        self,
        eligible_ids: Sequence[int],
        pred_cache: dict[int, PredictionOutput],
        single_modes: list[dict[str, Any]],
        *,
        sizes: Sequence[int],
    ) -> dict[str, Any]:
        by_id = {s["match_id"]: s for s in single_modes}
        by_play: dict[str, Any] = {}
        for pt in PLAY_TYPES:
            play_plans: dict[str, Any] = {}
            usable = [
                mid
                for mid in eligible_ids
                if by_id.get(mid, {}).get("plays", {}).get(pt, {}).get("available")
            ]
            for n in sizes:
                key = f"{n}x1"
                if len(usable) < n:
                    play_plans[key] = {
                        "ok": False,
                        "message": f"可用未开球场次不足 {n}（有模型的 {pt}）",
                        "legs": [],
                    }
                    continue
                # Prefer late kickoffs: eligible_ids already sorted desc
                chosen = usable[:n]
                legs = []
                combined = 1.0
                any_missing = False
                for mid in chosen:
                    block = by_id[mid]["plays"][pt]
                    legs.append(
                        {
                            "match_id": mid,
                            "jc_match_no": by_id[mid]["jc_match_no"],
                            "home_team": by_id[mid]["home_team"],
                            "away_team": by_id[mid]["away_team"],
                            "kickoff_at": by_id[mid]["kickoff_at"],
                            "play_type": pt,
                            "play_label": PLAY_LABELS[pt],
                            "selection_key": block["selection_key"],
                            "selection_label": block["selection_label"],
                            "model_prob": block["model_prob"],
                            "odds_decimal": block["odds_decimal"],
                            "missing_sp": block["missing_sp"],
                        }
                    )
                    combined *= float(block["model_prob"])
                    any_missing = any_missing or bool(block["missing_sp"])
                play_plans[key] = {
                    "ok": True,
                    "mode": "max_prob",
                    "research_only": True,
                    "combined_model_prob": round(combined, 8),
                    "missing_sp": any_missing,
                    "legs": legs,
                    "notes": [
                        f"最大概率{PLAY_LABELS[pt]}{n}串（晚场优先）",
                        "缺 SP 腿未写入赔率，不造赔率",
                    ],
                }
            by_play[pt] = play_plans

        mixed: dict[str, Any] = {}
        # Rotate play focus so mixed tickets cover score / totals / HTFT, not only 1x2.
        play_cycle = ("correct_score", "total_goals", "htft", "1x2", "handicap")
        for n in sizes:
            key = f"{n}x1"
            if len(eligible_ids) < n:
                mixed[key] = {"ok": False, "message": f"未开球场次不足 {n}", "legs": []}
                continue
            legs = []
            combined = 1.0
            any_missing = False
            for i, mid in enumerate(list(eligible_ids)[:n]):
                plays = by_id[mid]["plays"]
                want = play_cycle[i % len(play_cycle)]
                ordered = (want,) + tuple(p for p in play_cycle if p != want)
                block = None
                pt = None
                for cand in ordered:
                    b = plays.get(cand) or {}
                    if b.get("available"):
                        pt, block = cand, b
                        break
                if block is None or pt is None:
                    continue
                legs.append(
                    {
                        "match_id": mid,
                        "jc_match_no": by_id[mid]["jc_match_no"],
                        "home_team": by_id[mid]["home_team"],
                        "away_team": by_id[mid]["away_team"],
                        "kickoff_at": by_id[mid]["kickoff_at"],
                        "play_type": pt,
                        "play_label": PLAY_LABELS[pt],
                        "selection_key": block["selection_key"],
                        "selection_label": block["selection_label"],
                        "model_prob": block["model_prob"],
                        "odds_decimal": block["odds_decimal"],
                        "missing_sp": block["missing_sp"],
                    }
                )
                combined *= float(block["model_prob"])
                any_missing = any_missing or bool(block["missing_sp"])
            mixed[key] = {
                "ok": len(legs) == n,
                "mode": "max_prob_mixed",
                "research_only": True,
                "combined_model_prob": round(combined, 8) if legs else None,
                "missing_sp": any_missing,
                "legs": legs,
                "notes": [
                    "混合最大概率：晚场优先，腿位轮转比分→总球→半全场→胜平负→让球",
                    "每腿取该玩法模型众数；缺 SP 标 missing_sp，不造赔率",
                ],
            }

        return {
            "by_play": by_play,
            "mixed": mixed,
            "eligible_match_ids_late_first": list(eligible_ids),
        }
