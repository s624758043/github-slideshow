"""Data quality aggregation for /api/data-quality."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier, MarketType
from app.application.completeness import AssessCompleteness
from app.infrastructure import models as m


@dataclass
class QualitySummary:
    match_count: int
    by_tier: dict[str, int]
    with_jc_no: int
    with_jc_sp: int
    completeness_pass: int
    completeness_fail: int
    unresolved_entities: int
    latest_collected_at: Optional[str]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class DataQualityService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def summarize(self) -> QualitySummary:
        matches = self.session.scalars(select(m.Match)).all()
        by_tier: dict[str, int] = {}
        for tier in DataTier:
            by_tier[tier.value] = 0
        with_jc = 0
        with_sp = 0
        pass_n = 0
        fail_n = 0
        latest: Optional[str] = None
        assessor = AssessCompleteness(self.session)

        for match in matches:
            by_tier[match.data_tier] = by_tier.get(match.data_tier, 0) + 1
            if match.jc_match_no:
                with_jc += 1
            sp = self.session.scalar(
                select(func.count())
                .select_from(m.Odds)
                .where(
                    m.Odds.match_id == match.id,
                    m.Odds.market_type == MarketType.JC_SP.value,
                )
            )
            if sp:
                with_sp += 1
            report = assessor.assess(match.id)
            if report.passed:
                pass_n += 1
            else:
                fail_n += 1
            if match.collected_at and (latest is None or match.collected_at > latest):
                latest = match.collected_at

        unresolved = self.session.scalar(select(func.count()).select_from(m.UnresolvedEntity)) or 0

        return QualitySummary(
            match_count=len(matches),
            by_tier=by_tier,
            with_jc_no=with_jc,
            with_jc_sp=with_sp,
            completeness_pass=pass_n,
            completeness_fail=fail_n,
            unresolved_entities=int(unresolved),
            latest_collected_at=latest,
        )
