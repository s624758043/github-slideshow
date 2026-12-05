"""Parlay generation service."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier
from app.application.evaluate_value import PLAY_TYPES, EvaluateValue
from app.application.value_gate import assert_can_emit_value_conclusion
from app.domain.parlay import ParlayLeg, ParlayType, generate_parlays
from app.infrastructure import models as m

# Auto research plans only use plays that already have imported SP (no invented odds).
RESEARCH_PLAY_TYPES = ("1x2", "handicap")
RESEARCH_ONLY = "RESEARCH_ONLY"


@dataclass
class ParlayServiceResult:
    plans: list[dict[str, Any]]
    code: Optional[str]
    message: str
    research_only: bool = False
    skipped: list[str] | None = None
    notes: list[str] | None = None

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        if d.get("skipped") is None:
            d.pop("skipped", None)
        if d.get("notes") is None:
            d.pop("notes", None)
        return d


class ParlayService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def generate_from_matches(
        self,
        match_ids: Sequence[int],
        *,
        market_type: str = "jc_sp",
        parlay_types: Sequence[ParlayType] = ("2x1", "3x1", "6x1"),
        min_ev: float = 0.0,
        persist: bool = True,
        research_mode: bool = False,
    ) -> ParlayServiceResult:
        if research_mode:
            return self._generate_research(
                match_ids,
                market_type=market_type,
                parlay_types=parlay_types,
                min_ev=min_ev,
            )
        return self._generate_formal(
            match_ids,
            market_type=market_type,
            parlay_types=parlay_types,
            min_ev=min_ev,
            persist=persist,
        )

    def _generate_formal(
        self,
        match_ids: Sequence[int],
        *,
        market_type: str,
        parlay_types: Sequence[ParlayType],
        min_ev: float,
        persist: bool,
    ) -> ParlayServiceResult:
        candidates: list[ParlayLeg] = []
        for mid in match_ids:
            gate = assert_can_emit_value_conclusion(self.session, mid)
            if not gate.allowed:
                continue
            match = self.session.get(m.Match, mid)
            if match is None or match.data_tier == DataTier.SIMULATED.value:
                continue
            positives: list[dict] = []
            for pt in PLAY_TYPES:
                val = EvaluateValue(self.session).evaluate(
                    mid, market_type=market_type, play_type=pt, persist=False, min_ev=min_ev
                )
                if val.allowed and val.positive:
                    positives.extend(val.positive)
            if not positives:
                continue
            season = self.session.get(m.Season, match.season_id) if match.season_id else None
            league = self.session.get(m.League, season.league_id) if season and season.league_id else None
            for q in positives:
                candidates.append(
                    ParlayLeg(
                        match_id=mid,
                        jc_match_no=match.jc_match_no,
                        play_type=q["play_type"],
                        selection_key=q["selection_key"],
                        odds_decimal=q["odds_decimal"],
                        model_prob=q["model_prob"],
                        kickoff_at=match.kickoff_at,
                        league_code=league.code if league else None,
                        home_team_id=match.home_team_id,
                        away_team_id=match.away_team_id,
                        ev=q["ev"],
                    )
                )

        plans = generate_parlays(
            candidates, parlay_types=parlay_types, min_ev=min_ev
        )
        if not plans:
            return ParlayServiceResult(
                plans=[],
                code="NO_SUITABLE_OPPORTUNITY",
                message="没有合适机会：无法生成满足条件的过关组合",
                research_only=False,
            )

        out = self._plans_to_dicts(plans, persist=persist)
        return ParlayServiceResult(plans=out, code=None, message="ok", research_only=False)

    def _generate_research(
        self,
        match_ids: Sequence[int],
        *,
        market_type: str,
        parlay_types: Sequence[ParlayType],
        min_ev: float,
    ) -> ParlayServiceResult:
        """Research-only auto parlays: allow gated matches; only 1x2/handicap with real SP.

        Never invents odds, never persists formal plans, never touches freeze rows.
        """
        candidates: list[ParlayLeg] = []
        skipped: list[str] = []
        notes = [
            "研究用方案：数字仅供模型对照，不构成正式价值结论，不写稳胆/购买金额",
            "仅使用已有 SP 的胜平负/让球；缺 SP 玩法已跳过，不造赔率",
            "不落库正式串关计划，不覆盖赛前冻结预测",
        ]

        for mid in match_ids:
            match = self.session.get(m.Match, mid)
            if match is None:
                skipped.append(f"match {mid}: NOT_FOUND")
                continue
            if match.data_tier == DataTier.SIMULATED.value:
                skipped.append(f"{match.jc_match_no or mid}: simulated 跳过")
                continue

            season = self.session.get(m.Season, match.season_id) if match.season_id else None
            league = self.session.get(m.League, season.league_id) if season and season.league_id else None
            label = match.jc_match_no or str(mid)
            had_sp_quote = False

            for pt in RESEARCH_PLAY_TYPES:
                val = EvaluateValue(self.session).evaluate(
                    mid,
                    market_type=market_type,
                    play_type=pt,
                    sandbox=False,
                    persist=False,
                    min_ev=min_ev,
                )
                if not val.quotes:
                    if val.code in {"NO_PROBABILITY", "NOT_AVAILABLE"}:
                        skipped.append(f"{label} {pt}: {val.code}（无模型概率）")
                    else:
                        skipped.append(f"{label} {pt}: 缺 SP，已跳过（请手填或导入）")
                    continue
                for q in val.quotes:
                    odds = q.get("odds_decimal")
                    ev = q.get("ev")
                    prob = q.get("model_prob")
                    if odds is None or prob is None:
                        continue
                    had_sp_quote = True
                    if ev is None or float(ev) <= min_ev:
                        continue
                    candidates.append(
                        ParlayLeg(
                            match_id=mid,
                            jc_match_no=match.jc_match_no,
                            play_type=q.get("play_type") or pt,
                            selection_key=q["selection_key"],
                            odds_decimal=float(odds),
                            model_prob=float(prob),
                            kickoff_at=match.kickoff_at,
                            league_code=league.code if league else None,
                            home_team_id=match.home_team_id,
                            away_team_id=match.away_team_id,
                            ev=float(ev),
                        )
                    )
            if not had_sp_quote:
                skipped.append(f"{label}: 胜平负/让球均无可用 SP")

        if not candidates:
            return ParlayServiceResult(
                plans=[],
                code=RESEARCH_ONLY,
                message=(
                    "无研究方案腿：所选场次在胜平负/让球上缺少可用 SP，"
                    "或模型 EV 未达门槛；请导入/手填 SP 后再试（不造赔率）"
                ),
                research_only=True,
                skipped=skipped,
                notes=notes,
            )

        plans = generate_parlays(candidates, parlay_types=parlay_types, min_ev=min_ev)
        if not plans:
            return ParlayServiceResult(
                plans=[],
                code=RESEARCH_ONLY,
                message=(
                    f"研究计算：有 {len(candidates)} 条带 SP 的候选腿，"
                    "但无法组成满足关数/EV 的 2/3/6 串（非正式价值）"
                ),
                research_only=True,
                skipped=skipped,
                notes=notes,
            )

        out = self._plans_to_dicts(plans, persist=False)
        for row in out:
            row["research_only"] = True
            row["code"] = RESEARCH_ONLY
            row["notes"] = list(row.get("notes") or []) + [
                "研究用：非正式价值，不写稳胆/购买金额"
            ]
        return ParlayServiceResult(
            plans=out,
            code=RESEARCH_ONLY,
            message="研究用方案（RESEARCH_ONLY）：仅供模型对照，非正式价值结论",
            research_only=True,
            skipped=skipped,
            notes=notes,
        )

    def _plans_to_dicts(self, plans: Sequence, *, persist: bool) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for plan in plans:
            if persist:
                row = m.ParlayPlanRow(
                    name=None,
                    parlay_type=plan.parlay_type,
                    total_odds=plan.combined_odds,
                    combined_ev=plan.combined_ev,
                    correlation_json=json.dumps(plan.correlation_risks),
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
                self.session.add(row)
                self.session.flush()
                for leg in plan.legs:
                    self.session.add(
                        m.ParlayLegRow(
                            plan_id=row.id,
                            match_id=leg.match_id,
                            jc_match_no=leg.jc_match_no,
                            play_type=leg.play_type,
                            selection_key=leg.selection_key,
                            odds_decimal=leg.odds_decimal,
                            model_prob=leg.model_prob,
                        )
                    )
            out.append(
                {
                    "parlay_type": plan.parlay_type,
                    "combined_odds": plan.combined_odds,
                    "combined_prob": plan.combined_prob,
                    "combined_ev": plan.combined_ev,
                    "correlation_risks": plan.correlation_risks,
                    "notes": plan.notes,
                    "legs": [asdict(leg) for leg in plan.legs],
                }
            )
        if persist:
            self.session.commit()
        return out
