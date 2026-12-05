"""自选混合过关（M串1）— 用户挑选跨玩法的腿，系统算注数、组合赔率、独立近似概率与期望。

不是荐单：不挑选项、不凑预算；只对用户给定的组合做算术与规则校验。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from itertools import combinations, product
from typing import Any, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier, MarketType
from app.application.predict import PredictMatch, PredictionOutput
from app.application.value_gate import assert_can_emit_value_conclusion
from app.domain.parlay import ParlayLeg, correlation_risks
from app.infrastructure import models as m

# 竞彩各玩法最多可串关数；混合过关取所含玩法的最小值
JC_MAX_LEGS = {"1x2": 8, "handicap": 8, "total_goals": 6, "correct_score": 4, "htft": 4}
PLAY_LABELS = {
    "1x2": "胜平负",
    "handicap": "让球胜平负",
    "total_goals": "总进球",
    "correct_score": "比分",
    "htft": "半全场",
}
MAX_TICKETS = 5000


@dataclass
class LegInput:
    match_id: int
    play_type: str
    selection_key: str
    odds_decimal: Optional[float] = None  # 用户手填 SP（导入里没有时）


@dataclass
class ResolvedLeg:
    match_id: int
    jc_match_no: Optional[str]
    home_team: str
    away_team: str
    play_type: str
    selection_key: str
    odds_decimal: float
    odds_source: str
    model_prob: float
    research_only: bool
    research_reasons: list[str]
    warnings: list[str]
    kickoff_at: str
    league_code: Optional[str]
    home_team_id: int
    away_team_id: int


@dataclass
class MixedParlayResult:
    ok: bool
    code: Optional[str]
    message: str
    legs: list[dict[str, Any]] = field(default_factory=list)
    leg_errors: list[dict[str, Any]] = field(default_factory=list)
    tickets: list[dict[str, Any]] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)
    research_only: bool = True
    warnings: list[str] = field(default_factory=list)
    correlation_risks: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class MixedParlayService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self._pred_cache: dict[int, PredictionOutput] = {}

    def _predict(self, match: m.Match) -> PredictionOutput:
        if match.id not in self._pred_cache:
            self._pred_cache[match.id] = PredictMatch(self.session).predict(
                match.id, sandbox=match.data_tier == DataTier.SIMULATED.value
            )
        return self._pred_cache[match.id]

    def _resolve(self, leg: LegInput) -> tuple[Optional[ResolvedLeg], Optional[dict[str, Any]]]:
        def err(code: str, msg: str):
            return None, {**asdict(leg), "code": code, "message": msg}

        if leg.play_type not in JC_MAX_LEGS:
            return err("BAD_PLAY_TYPE", f"未知玩法 {leg.play_type}")
        match = self.session.get(m.Match, leg.match_id)
        if match is None:
            return err("NOT_FOUND", "比赛不存在")
        if not (match.jc_match_no and match.jc_match_no.strip()):
            return err("MISSING_JC_NO", "无竞彩编号，不能串关")
        pred = self._predict(match)
        probs = pred.market_probs(leg.play_type)
        if probs is None:
            if pred.probability_status != "OK":
                return err("NO_PROBABILITY", pred.probability_reason or "无概率")
            return err("NOT_AVAILABLE", pred.htft_reason or "半全场不可用")
        if leg.selection_key not in probs:
            return err("BAD_SELECTION", f"{PLAY_LABELS[leg.play_type]}无此选项 {leg.selection_key}")

        q = select(m.Odds).where(
            m.Odds.match_id == match.id,
            m.Odds.market_type == MarketType.JC_SP.value,
            m.Odds.play_type == leg.play_type,
            m.Odds.selection_key == leg.selection_key,
        )
        if leg.play_type == "handicap":
            q = q.where(m.Odds.handicap_line == (pred.handicap_line or 0.0))
        row = self.session.scalar(q.order_by(m.Odds.collected_at.desc()).limit(1))
        if leg.odds_decimal is not None:
            if leg.odds_decimal <= 1.0:
                return err("BAD_ODDS", "SP 必须 > 1")
            odds, src = float(leg.odds_decimal), "user_input"
        elif row is not None and row.source_name and row.collected_at:
            odds, src = float(row.odds_decimal), f"imported:{row.source_name}"
        else:
            return err("MISSING_ODDS", "无该选项 SP：请导入或手填当前 SP")

        reasons: list[str] = []
        gate = assert_can_emit_value_conclusion(
            self.session, match.id, sandbox=match.data_tier == DataTier.SIMULATED.value
        )
        if not gate.allowed:
            reasons.append(f"{gate.code}: {gate.message}")
        if pred.param_selection.get("lambda_source") == "external":
            reasons.append("外部 λ，未经本系统回测")
        if src == "user_input":
            reasons.append("SP 为手填")

        season = self.session.get(m.Season, match.season_id) if match.season_id else None
        league = self.session.get(m.League, season.league_id) if season and season.league_id else None
        home = self.session.get(m.Team, match.home_team_id)
        away = self.session.get(m.Team, match.away_team_id)
        return (
            ResolvedLeg(
                match_id=match.id,
                jc_match_no=match.jc_match_no,
                home_team=home.name if home else str(match.home_team_id),
                away_team=away.name if away else str(match.away_team_id),
                play_type=leg.play_type,
                selection_key=leg.selection_key,
                odds_decimal=odds,
                odds_source=src,
                model_prob=float(probs[leg.selection_key]),
                research_only=bool(reasons) or pred.research_only,
                research_reasons=reasons,
                warnings=list(getattr(pred, "warnings", []) or []),
                kickoff_at=match.kickoff_at,
                league_code=league.code if league else None,
                home_team_id=match.home_team_id,
                away_team_id=match.away_team_id,
            ),
            None,
        )

    def build(
        self,
        legs: Sequence[LegInput],
        *,
        sizes: Sequence[int],
        stake_per_ticket: float = 2.0,
        multiplier: int = 1,
    ) -> MixedParlayResult:
        if multiplier < 1 or stake_per_ticket <= 0:
            raise ValueError("multiplier ≥ 1 且 stake_per_ticket > 0")
        resolved: list[ResolvedLeg] = []
        errors: list[dict[str, Any]] = []
        seen: set[tuple[int, str, str]] = set()
        for leg in legs:
            k = (leg.match_id, leg.play_type, leg.selection_key)
            if k in seen:
                continue
            seen.add(k)
            r, e = self._resolve(leg)
            if e:
                errors.append(e)
            elif r:
                resolved.append(r)

        by_match: dict[int, list[ResolvedLeg]] = {}
        for r in resolved:
            by_match.setdefault(r.match_id, []).append(r)
        n_matches = len(by_match)
        if n_matches < 2:
            return MixedParlayResult(
                ok=False,
                code="NEED_TWO_MATCHES",
                message="混合过关至少需要两场不同比赛的有效选项",
                legs=[asdict(r) for r in resolved],
                leg_errors=errors,
            )

        sizes = sorted({int(s) for s in sizes if 2 <= int(s) <= 8})
        if not sizes:
            raise ValueError("sizes 需在 2–8 之间（M串1）")

        tickets: list[dict[str, Any]] = []
        skipped: list[str] = []
        truncated = False
        match_ids = sorted(by_match)
        for size in sizes:
            if size > n_matches:
                skipped.append(f"{size}串1：只有 {n_matches} 场")
                continue
            for combo in combinations(match_ids, size):
                for picks in product(*(by_match[mid] for mid in combo)):
                    limit = min(JC_MAX_LEGS[p.play_type] for p in picks)
                    if size > limit:
                        skipped.append(
                            f"{size}串1 含{'/'.join(sorted({PLAY_LABELS[p.play_type] for p in picks}))}"
                            f"，竞彩最多 {limit} 关"
                        )
                        continue
                    odds = prob = 1.0
                    for p in picks:
                        odds *= p.odds_decimal
                        prob *= p.model_prob
                    stake = stake_per_ticket * multiplier
                    tickets.append(
                        {
                            "size": size,
                            "legs": [
                                f"{p.jc_match_no} {PLAY_LABELS[p.play_type]}:{p.selection_key}@{p.odds_decimal:g}"
                                for p in picks
                            ],
                            "combined_odds": odds,
                            "combined_prob": prob,
                            "ev": prob * odds - 1.0,
                            "stake": stake,
                            "return_if_win": odds * stake,
                        }
                    )
                    if len(tickets) >= MAX_TICKETS:
                        truncated = True
                        break
                if truncated:
                    break
            if truncated:
                break

        if not tickets:
            return MixedParlayResult(
                ok=False,
                code="NO_VALID_TICKET",
                message="；".join(sorted(set(skipped))) or "没有可出的注",
                legs=[asdict(r) for r in resolved],
                leg_errors=errors,
            )

        total_stake = sum(t["stake"] for t in tickets)
        expected_return = sum(t["combined_prob"] * t["return_if_win"] for t in tickets)
        research = any(r.research_only for r in resolved)
        risks = correlation_risks(
            [
                ParlayLeg(
                    match_id=r.match_id,
                    jc_match_no=r.jc_match_no,
                    play_type=r.play_type,
                    selection_key=r.selection_key,
                    odds_decimal=r.odds_decimal,
                    model_prob=r.model_prob,
                    kickoff_at=r.kickoff_at,
                    league_code=r.league_code,
                    home_team_id=r.home_team_id,
                    away_team_id=r.away_team_id,
                )
                for r in resolved
            ]
        )
        positive = [t for t in tickets if t["ev"] > 0]
        all_research = bool(resolved) and all(r.research_only for r in resolved)
        if all_research:
            code = "RESEARCH_ONLY"
            message = (
                "研究用：全部腿均为研究用（外部 λ / 不完整数据 / 手填 SP 等），"
                "数字仅供参考，不构成正式价值结论"
            )
        elif not positive:
            code = "NO_POSITIVE_EV"
            message = "没有合适机会：所有注的模型期望均 ≤ 0"
        else:
            code, message = None, "ok"
        return MixedParlayResult(
            ok=True,
            code=code,
            message=message,
            legs=[asdict(r) for r in resolved],
            leg_errors=errors,
            tickets=sorted(tickets, key=lambda t: t["ev"], reverse=True),
            summary={
                "n_matches": n_matches,
                "n_tickets": len(tickets),
                "truncated": truncated,
                "total_stake": total_stake,
                "expected_return": expected_return,
                "expected_profit": expected_return - total_stake,
                "max_single_return": max(t["return_if_win"] for t in tickets),
                "positive_ev_tickets": len(positive),
                "actionable_positive_ev": 0 if research else len(positive),
                "skipped": sorted(set(skipped)),
            },
            research_only=research,
            warnings=sorted({w for r in resolved for w in r.warnings}),
            correlation_risks=risks,
            notes=[
                "单注概率按跨场独立相乘近似；期望回报为各注期望之和（线性，不依赖独立假设）",
                "同场多选只会出现在不同注里（复式拆分），同一注不含同场两个选项",
                "实际奖金以出票时 SP 为准；竞彩单注奖金另有上限",
                "研究用：全部腿研究用时 code=RESEARCH_ONLY；EV 不构成正式价值结论",
            ],
        )
