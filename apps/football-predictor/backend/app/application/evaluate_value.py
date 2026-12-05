"""EvaluateValue — single-market EV with completeness / simulated gates."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import MarketType
from app.application.predict import PredictMatch
from app.application.value_gate import (
    INCOMPLETE_DATA,
    SIMULATED_DATA_BLOCKED,
    assert_can_emit_value_conclusion,
)
from app.domain.value import (
    MARKET_MIXED,
    NO_SUITABLE_OPPORTUNITY,
    ValueQuote,
    assert_single_market,
    evaluate_selection,
    filter_positive_ev,
    identity_calibrate,
)
from app.infrastructure import models as m

PLAY_TYPES = ("1x2", "handicap", "total_goals", "correct_score", "htft")
NO_PROBABILITY = "NO_PROBABILITY"
NOT_AVAILABLE = "NOT_AVAILABLE"
RESEARCH_ONLY = "RESEARCH_ONLY"


@dataclass
class ValueEvalResult:
    match_id: int
    market_type: str
    allowed: bool
    code: Optional[str]
    message: str
    quotes: list[dict[str, Any]]
    positive: list[dict[str, Any]]
    research_only: bool
    play_type: str = "1x2"
    probs: dict[str, float] = field(default_factory=dict)
    prob_status: str = "OK"
    prob_reason: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    actionable: bool = False  # True only when formal (non-research) positive EV exists

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class EvaluateValue:
    def __init__(self, session: Session) -> None:
        self.session = session

    def evaluate(
        self,
        match_id: int,
        *,
        market_type: str,
        play_type: str = "1x2",
        sandbox: bool = False,
        persist: bool = True,
        min_ev: float = 0.0,
    ) -> ValueEvalResult:
        if market_type not in {m.value for m in MarketType}:
            raise ValueError(f"unknown market_type: {market_type}")
        if play_type not in PLAY_TYPES:
            raise ValueError(f"unknown play_type: {play_type}")

        gate = assert_can_emit_value_conclusion(self.session, match_id, sandbox=sandbox)
        research_only = not gate.allowed

        # Still allow computing research quotes when incomplete/simulated, but never persist formal.
        pred = PredictMatch(self.session).predict(match_id, sandbox=sandbox or research_only)
        probs = pred.market_probs(play_type)
        if probs is None:
            status = NO_PROBABILITY if pred.probability_status != "OK" else NOT_AVAILABLE
            reason = pred.probability_reason if status == NO_PROBABILITY else pred.htft_reason
            return ValueEvalResult(
                match_id=match_id,
                market_type=market_type,
                allowed=False,
                code=status,
                message=reason or status,
                quotes=[],
                positive=[],
                research_only=True,
                play_type=play_type,
                prob_status=status,
                prob_reason=reason,
            )
        research_only = research_only or pred.research_only
        extra = dict(play_type=play_type, probs=probs)

        odds_rows = self.session.scalars(
            select(m.Odds).where(
                m.Odds.match_id == match_id,
                m.Odds.play_type == play_type,
            )
        ).all()
        if not odds_rows:
            return ValueEvalResult(
                match_id=match_id,
                market_type=market_type,
                allowed=False,
                code=INCOMPLETE_DATA if gate.code is None else gate.code,
                message="no odds rows for match/play_type",
                quotes=[],
                positive=[],
                research_only=True,
                **extra,
            )

        try:
            assert_single_market([o.market_type for o in odds_rows if o.market_type])
        except ValueError:
            # Filter to requested market; if caller asks one market, only use that lane.
            pass

        lane = [o for o in odds_rows if o.market_type == market_type]
        if not lane:
            return ValueEvalResult(
                match_id=match_id,
                market_type=market_type,
                allowed=False,
                code=INCOMPLETE_DATA,
                message=f"no odds for market_type={market_type}",
                quotes=[],
                positive=[],
                research_only=True,
                **extra,
            )
        # OD-02/03: refuse if somehow mixed inside lane (shouldn't) or if caller tries to mix
        try:
            assert_single_market([o.market_type for o in lane])
        except ValueError as exc:
            return ValueEvalResult(
                match_id=match_id,
                market_type=market_type,
                allowed=False,
                code=MARKET_MIXED,
                message=str(exc),
                quotes=[],
                positive=[],
                research_only=True,
                **extra,
            )

        quotes: list[ValueQuote] = []
        for o in lane:
            # OD-05: require provenance for formal value
            if not (o.source_name and o.collected_at):
                continue
            sel = o.selection_key
            if sel not in probs:
                continue
            if play_type == "handicap" and (
                o.handicap_line is None or float(o.handicap_line) != float(pred.handicap_line or 0.0)
            ):
                continue
            quotes.append(
                evaluate_selection(
                    market_type=market_type,
                    play_type=play_type,
                    selection_key=sel,
                    model_prob=probs[sel],
                    odds_decimal=o.odds_decimal,
                    calibrate=identity_calibrate,
                    min_ev=min_ev,
                )
            )

        positive, empty_code = filter_positive_ev(quotes, min_ev=min_ev)
        quote_dicts = [asdict(q) for q in quotes]
        pos_dicts = [asdict(q) for q in positive]

        if research_only:
            return ValueEvalResult(
                match_id=match_id,
                market_type=market_type,
                allowed=False,
                code=RESEARCH_ONLY,
                message=(
                    gate.message
                    if not gate.allowed
                    else "研究用：外部 λ / 不完整数据等，数字仅供参考，不构成正式价值结论"
                ),
                quotes=quote_dicts,
                positive=[],  # formal positive list empty when gated
                research_only=True,
                warnings=list(getattr(pred, "warnings", []) or []),
                actionable=False,
                **extra,
            )

        if persist and positive:
            for q in positive:
                self.session.add(
                    m.ValueEval(
                        run_id=pred.run_id,
                        market_type=q.market_type,
                        play_type=q.play_type,
                        selection_key=q.selection_key,
                        model_prob=q.model_prob,
                        odds_decimal=q.odds_decimal,
                        fair_odds=q.fair_odds,
                        ev=q.ev,
                        breakeven_prob=q.breakeven_prob,
                    )
                )
            self.session.commit()

        warn = list(getattr(pred, "warnings", []) or [])
        if not positive:
            return ValueEvalResult(
                match_id=match_id,
                market_type=market_type,
                allowed=True,
                code=empty_code or NO_SUITABLE_OPPORTUNITY,
                message="没有合适机会：无正期望选项",
                quotes=quote_dicts,
                positive=[],
                research_only=False,
                warnings=warn,
                actionable=False,
                **extra,
            )

        return ValueEvalResult(
            match_id=match_id,
            market_type=market_type,
            allowed=True,
            code=None,
            message="ok",
            quotes=quote_dicts,
            positive=pos_dicts,
            research_only=False,
            warnings=warn,
            actionable=True,
            **extra,
        )
