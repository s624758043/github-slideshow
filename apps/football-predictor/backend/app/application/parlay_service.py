"""Parlay generation service."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier
from app.application.evaluate_value import PLAY_TYPES, EvaluateValue
from app.application.value_gate import assert_can_emit_value_conclusion
from app.domain.parlay import ParlayLeg, ParlayType, generate_parlays
from app.infrastructure import models as m


@dataclass
class ParlayServiceResult:
    plans: list[dict[str, Any]]
    code: Optional[str]
    message: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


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
            )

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
        return ParlayServiceResult(plans=out, code=None, message="ok")
