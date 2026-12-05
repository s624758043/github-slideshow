"""Staking allocation service."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.domain.staking import StakeOpportunity, allocate_bankroll
from app.infrastructure import models as m


@dataclass
class StakingServiceResult:
    result: dict[str, Any]
    persisted_id: Optional[int]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class StakingService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def allocate(
        self,
        opportunities: Sequence[dict[str, Any]],
        *,
        bankroll: float,
        reserve: float = 0.0,
        max_stake_pct: float = 0.05,
        kelly_fraction_q: float = 0.25,
        max_per_match: Optional[float] = None,
        max_per_day: Optional[float] = None,
        fixed_stake: Optional[float] = None,
        persist: bool = True,
    ) -> StakingServiceResult:
        opps = [
            StakeOpportunity(
                key=o["key"],
                prob=float(o["prob"]),
                odds_decimal=float(o["odds_decimal"]),
                ev=float(o["ev"]),
                match_id=o.get("match_id"),
                kickoff_day=o.get("kickoff_day"),
            )
            for o in opportunities
        ]
        plan = allocate_bankroll(
            opps,
            bankroll=bankroll,
            reserve=reserve,
            max_stake_pct=max_stake_pct,
            kelly_fraction_q=kelly_fraction_q,
            max_per_match=max_per_match,
            max_per_day=max_per_day,
            fixed_stake=fixed_stake,
        )
        payload = {
            "allocations": [asdict(a) for a in plan.allocations],
            "total_stake": plan.total_stake,
            "warning_code": plan.warning_code,
            "message": plan.message,
            "notes": plan.notes,
        }
        pid = None
        if persist:
            row = m.StakingPlanRow(
                bankroll=bankroll,
                reserve=reserve,
                max_stake_pct=max_stake_pct,
                kelly_fraction=kelly_fraction_q,
                allocation_json=json.dumps(payload),
                warning_code=plan.warning_code,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            self.session.add(row)
            self.session.commit()
            pid = row.id
        return StakingServiceResult(result=payload, persisted_id=pid)
