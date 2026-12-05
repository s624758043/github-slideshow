"""赛前冻结：每场只允许一个 primary 版本；其他版本只能登记为 control（对照实验）。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier, MarketType
from app.application.predict import PredictMatch
from app.infrastructure import models as m

ROLES = ("primary", "control")


class FreezeError(ValueError):
    def __init__(self, code: str, message: str, existing: Optional[dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.existing = existing


def _row_dict(row: m.PrematchFreeze) -> dict[str, Any]:
    return {
        "id": row.id,
        "match_id": row.match_id,
        "role": row.role,
        "model_version": row.model_version,
        "input_hash": row.input_hash,
        "run_id": row.run_id,
        "payload_sha256": row.payload_sha256,
        "frozen_at": row.frozen_at,
        "note": row.note,
        "payload": json.loads(row.payload_json),
    }


def list_freezes(session: Session, match_id: int) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(m.PrematchFreeze)
        .where(m.PrematchFreeze.match_id == match_id)
        .order_by(m.PrematchFreeze.frozen_at)
    ).all()
    return [_row_dict(r) for r in rows]


def freeze_prediction(
    session: Session,
    match_id: int,
    *,
    role: str = "primary",
    note: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    if role not in ROLES:
        raise FreezeError("BAD_ROLE", f"role 只能是 {ROLES}")
    match = session.get(m.Match, match_id)
    if match is None:
        raise FreezeError("NOT_FOUND", "比赛不存在")
    now = now or datetime.now(timezone.utc)
    if datetime.fromisoformat(match.kickoff_at.replace("Z", "+00:00")) <= now:
        raise FreezeError("AFTER_KICKOFF", "已开球，不能做赛前冻结")
    if role == "primary":
        existing = session.scalar(
            select(m.PrematchFreeze).where(
                m.PrematchFreeze.match_id == match_id, m.PrematchFreeze.role == "primary"
            )
        )
        if existing is not None:
            raise FreezeError(
                "ALREADY_FROZEN",
                "该场已有主冻结版本；其他版本只能登记为 control（对照实验）",
                _row_dict(existing),
            )

    pred = PredictMatch(session).predict(
        match_id, sandbox=match.data_tier == DataTier.SIMULATED.value
    )
    odds = session.scalars(
        select(m.Odds).where(
            m.Odds.match_id == match_id, m.Odds.market_type == MarketType.JC_SP.value
        )
    ).all()
    payload = {
        "prediction": pred.as_dict(),
        "odds_snapshot": [
            {
                "play_type": o.play_type,
                "selection_key": o.selection_key,
                "handicap_line": o.handicap_line,
                "odds_decimal": o.odds_decimal,
                "source_name": o.source_name,
                "collected_at": o.collected_at,
            }
            for o in odds
        ],
        "fixture_ref": match.fixture_ref,
        "fixture_verify_status": match.fixture_verify_status,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    row = m.PrematchFreeze(
        match_id=match_id,
        role=role,
        model_version=pred.model_version,
        input_hash=pred.input_hash or "NO_PROBABILITY",
        run_id=pred.run_id,
        payload_json=raw,
        payload_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        frozen_at=now.isoformat(),
        note=note,
    )
    session.add(row)
    session.commit()
    return _row_dict(row)
