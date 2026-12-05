"""AssessCompleteness — 编号 / 积分 / 伤停 / 主客样本 / 竞彩 SP 溯源检查."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.adapters.dtos import MarketType
from app.infrastructure import models as m

VERIFIED_FIXTURE_STATUSES = frozenset({"VERIFIED_SCREENSHOT", "VERIFIED_OFFICIAL"})


@dataclass
class CheckItem:
    key: str
    ok: bool
    detail: str


@dataclass
class CompletenessReport:
    match_id: int
    passed: bool
    items: list[CheckItem] = field(default_factory=list)
    data_tier: Optional[str] = None
    rejection_code: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "match_id": self.match_id,
            "passed": self.passed,
            "data_tier": self.data_tier,
            "rejection_code": self.rejection_code,
            "items": [c.__dict__ for c in self.items],
        }


def _has_provenance(source_name: Optional[str], collected_at: Optional[str]) -> bool:
    return bool(source_name and str(source_name).strip() and collected_at and str(collected_at).strip())


class AssessCompleteness:
    """M1 completeness gate for value conclusions."""

    def __init__(self, session: Session, *, min_venue_samples: int = 1) -> None:
        self.session = session
        self.min_venue_samples = min_venue_samples

    def assess(self, match_id: int) -> CompletenessReport:
        match = self.session.get(m.Match, match_id)
        if match is None:
            return CompletenessReport(
                match_id=match_id,
                passed=False,
                items=[CheckItem("match", False, "match not found")],
                rejection_code="INCOMPLETE_DATA",
            )

        items: list[CheckItem] = []

        # 1) 竞彩编号 + 比赛溯源
        jc_ok = bool(match.jc_match_no and str(match.jc_match_no).strip())
        items.append(
            CheckItem(
                "jc_match_no",
                jc_ok,
                "present" if jc_ok else "missing jc_match_no",
            )
        )
        match_prov = _has_provenance(match.source_name, match.collected_at)
        items.append(
            CheckItem(
                "match_provenance",
                match_prov,
                "ok" if match_prov else "match missing source_name/collected_at",
            )
        )

        verified = (match.fixture_verify_status or "").upper() in VERIFIED_FIXTURE_STATUSES
        fx_ok = verified and bool(match.fixture_ref and str(match.fixture_ref).strip())
        items.append(
            CheckItem(
                "fixture_verified",
                fx_ok,
                f"{match.fixture_verify_status} · {match.fixture_ref}"
                if fx_ok
                else "赛程未对截图/官方 ID 核验（fixture_ref + fixture_verify_status）",
            )
        )

        # 2) 积分快照（主客各至少一条带溯源）
        for team_id, label in (
            (match.home_team_id, "home_standing"),
            (match.away_team_id, "away_standing"),
        ):
            snap = self.session.scalar(
                select(m.StandingSnapshot)
                .where(m.StandingSnapshot.team_id == team_id)
                .order_by(m.StandingSnapshot.as_of.desc())
                .limit(1)
            )
            ok = snap is not None and _has_provenance(snap.source_name, snap.collected_at)
            items.append(
                CheckItem(
                    label,
                    ok,
                    "ok" if ok else "missing standing with provenance",
                )
            )

        # 3) 伤停：每队至少一条带溯源的伤停或「已确认无伤停」
        for team_id, label in (
            (match.home_team_id, "home_injury_coverage"),
            (match.away_team_id, "away_injury_coverage"),
        ):
            rows = self.session.scalars(
                select(m.Injury).where(
                    m.Injury.team_id == team_id,
                    or_(m.Injury.match_id == match_id, m.Injury.match_id.is_(None)),
                )
            ).all()
            ok = any(_has_provenance(r.source_name, r.collected_at) for r in rows)
            items.append(
                CheckItem(
                    label,
                    ok,
                    "ok" if ok else "missing injury coverage with provenance",
                )
            )

        # 4) 主客场历史样本（有赛果且赛果带溯源；kickoff 早于本场）
        home_samples = self._venue_sample_count(
            match.home_team_id, venue="home", before=match.kickoff_at
        )
        away_samples = self._venue_sample_count(
            match.away_team_id, venue="away", before=match.kickoff_at
        )
        home_ok = home_samples >= self.min_venue_samples
        away_ok = away_samples >= self.min_venue_samples
        items.append(
            CheckItem(
                "home_venue_sample",
                home_ok,
                f"sample_size={home_samples}",
            )
        )
        items.append(
            CheckItem(
                "away_venue_sample",
                away_ok,
                f"sample_size={away_samples}",
            )
        )

        # 5) 竞彩 SP（至少一条 1x2，带溯源）
        sp_rows = self.session.scalars(
            select(m.Odds).where(
                m.Odds.match_id == match_id,
                m.Odds.market_type == MarketType.JC_SP.value,
            )
        ).all()
        sp_ok = any(
            _has_provenance(o.source_name, o.collected_at) for o in sp_rows
        )
        items.append(
            CheckItem(
                "jc_sp_odds",
                sp_ok,
                "ok" if sp_ok else "missing jc_sp odds with provenance",
            )
        )

        passed = all(i.ok for i in items)
        return CompletenessReport(
            match_id=match_id,
            passed=passed,
            items=items,
            data_tier=match.data_tier,
            rejection_code=None if passed else "INCOMPLETE_DATA",
        )

    def _venue_sample_count(self, team_id: int, *, venue: str, before: str) -> int:
        if venue == "home":
            team_col = m.Match.home_team_id
        else:
            team_col = m.Match.away_team_id
        q = (
            select(func.count())
            .select_from(m.Match)
            .join(m.MatchResult, m.MatchResult.match_id == m.Match.id)
            .where(
                team_col == team_id,
                m.Match.kickoff_at < before,
                m.MatchResult.source_name.is_not(None),
                m.MatchResult.collected_at.is_not(None),
            )
        )
        return int(self.session.scalar(q) or 0)
