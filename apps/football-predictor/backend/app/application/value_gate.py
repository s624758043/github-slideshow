"""Gate for emitting value / analysis conclusions (not a tip sheet)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier
from app.application.completeness import AssessCompleteness, CompletenessReport
from app.infrastructure import models as m

INCOMPLETE_DATA = "INCOMPLETE_DATA"
SIMULATED_DATA_BLOCKED = "SIMULATED_DATA_BLOCKED"


@dataclass
class ValueGateResult:
    allowed: bool
    code: Optional[str]
    message: str
    completeness: CompletenessReport


def assert_can_emit_value_conclusion(
    session: Session, match_id: int, *, sandbox: bool = False
) -> ValueGateResult:
    completeness = AssessCompleteness(session).assess(match_id)
    match = session.get(m.Match, match_id)

    if sandbox:
        return ValueGateResult(
            allowed=False,
            code=SIMULATED_DATA_BLOCKED,
            message="sandbox runs cannot emit formal value conclusions",
            completeness=completeness,
        )

    if match and match.data_tier == DataTier.SIMULATED.value:
        return ValueGateResult(
            allowed=False,
            code=SIMULATED_DATA_BLOCKED,
            message="simulated data cannot enter formal value conclusions",
            completeness=completeness,
        )

    if not completeness.passed:
        return ValueGateResult(
            allowed=False,
            code=INCOMPLETE_DATA,
            message="data incomplete; refuse value conclusion rather than fabricate",
            completeness=completeness,
        )

    return ValueGateResult(
        allowed=True,
        code=None,
        message="ok",
        completeness=completeness,
    )


def try_emit_analysis_conclusion(
    session: Session,
    *,
    match_id: int,
    market_type: str,
    play_type: str,
    selection_key: str,
    reason_json: Optional[str] = None,
    sandbox: bool = False,
) -> tuple[Optional[m.AnalysisConclusion], ValueGateResult]:
    gate = assert_can_emit_value_conclusion(session, match_id, sandbox=sandbox)
    if not gate.allowed:
        return None, gate
    row = m.AnalysisConclusion(
        match_id=match_id,
        market_type=market_type,
        play_type=play_type,
        selection_key=selection_key,
        reason_json=reason_json,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    session.add(row)
    session.commit()
    return row, gate
