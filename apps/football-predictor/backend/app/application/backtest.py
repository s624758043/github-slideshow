"""Rolling time-ordered backtest — no future leakage; no fabricated results."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier, MarketType
from app.application.predict import DEFAULT_MODEL_VERSION, PredictMatch
from app.domain.backtest_metrics import (
    BacktestObservation,
    aggregate_metrics,
    assert_time_ordered,
)
from app.infrastructure import models as m


@dataclass
class BacktestServiceResult:
    backtest_id: Optional[int]
    model_version: str
    metrics: dict[str, Any]
    n_rows: int
    data_tier_note: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class RunBacktest:
    def __init__(
        self,
        session: Session,
        *,
        model_version: str = DEFAULT_MODEL_VERSION,
        params: Optional[dict[str, Any]] = None,
    ) -> None:
        self.session = session
        self.model_version = model_version
        self.params = params

    def run(
        self,
        *,
        match_ids: Optional[Sequence[int]] = None,
        require_official_for_calibration: bool = False,
        market_type_for_roi: str = MarketType.JC_SP.value,
        persist: bool = True,
    ) -> BacktestServiceResult:
        q = (
            select(m.Match, m.MatchResult)
            .join(m.MatchResult, m.MatchResult.match_id == m.Match.id)
            .order_by(m.Match.kickoff_at.asc())
        )
        if match_ids:
            q = q.where(m.Match.id.in_(list(match_ids)))
        pairs = self.session.execute(q).all()
        if not pairs:
            return BacktestServiceResult(
                backtest_id=None,
                model_version=self.model_version,
                metrics={"overall": {"n": 0}},
                n_rows=0,
                data_tier_note="empty",
                message="no settled matches with results — refusing to fabricate",
            )

        kickoffs = [match.kickoff_at for match, _ in pairs]
        assert_time_ordered(kickoffs)

        tiers = {match.data_tier for match, _ in pairs}
        if require_official_for_calibration and DataTier.SIMULATED.value in tiers:
            return BacktestServiceResult(
                backtest_id=None,
                model_version=self.model_version,
                metrics={},
                n_rows=0,
                data_tier_note="simulated_present",
                message="calibration backtest refused: dataset contains simulated rows",
            )

        observations: list[BacktestObservation] = []
        skipped_no_probability = 0
        row_payloads: list[tuple[int, str, dict, dict]] = []

        for match, result in pairs:
            # Predict using only history before kickoff (PredictMatch uses kickoff as cutoff)
            out = PredictMatch(
                self.session, model_version=self.model_version, params=self.params
            ).predict(
                match.id,
                sandbox=match.data_tier == DataTier.SIMULATED.value,
            )
            if out.feature_cutoff > match.kickoff_at:
                raise ValueError("FUTURE_LEAK: feature_cutoff after kickoff")
            if out.probability_status != "OK":
                skipped_no_probability += 1
                continue
            # Verify no training result used this match itself
            # (PredictMatch samples kickoff_at < cutoff; cutoff == kickoff)

            actual = _actual_1x2(result.ft_home_goals, result.ft_away_goals)
            season = self.session.get(m.Season, match.season_id) if match.season_id else None
            league = (
                self.session.get(m.League, season.league_id)
                if season and season.league_id
                else None
            )
            sel, sel_odds = self._roi_selection(
                match.id, out.one_x_two, market_type_for_roi
            )
            obs = BacktestObservation(
                match_id=match.id,
                kickoff_at=match.kickoff_at,
                feature_cutoff=out.feature_cutoff,
                league_code=league.code if league else None,
                venue_perspective="home",
                odds_decimal=sel_odds,
                p_home=out.one_x_two["H"],
                p_draw=out.one_x_two["D"],
                p_away=out.one_x_two["A"],
                actual=actual,
                selected=sel,
                selected_odds=sel_odds,
            )
            observations.append(obs)
            row_payloads.append(
                (
                    match.id,
                    out.feature_cutoff,
                    {
                        "one_x_two": out.one_x_two,
                        "lambda_home": out.lambda_home,
                        "lambda_away": out.lambda_away,
                        "input_hash": out.input_hash,
                        "model_version": out.model_version,
                    },
                    {
                        "ft_home_goals": result.ft_home_goals,
                        "ft_away_goals": result.ft_away_goals,
                        "actual_1x2": actual,
                    },
                )
            )

        metrics = aggregate_metrics(observations)
        metrics["skipped_no_probability"] = skipped_no_probability
        note = (
            "contains_simulated"
            if DataTier.SIMULATED.value in tiers
            else "official_or_manual"
        )
        if DataTier.SIMULATED.value in tiers:
            metrics["disclaimer"] = (
                "metrics computed on simulated/fixture data for engine tests; "
                "not an official calibration claim"
            )

        bid = None
        if persist:
            run = m.BacktestRun(
                model_version=self.model_version,
                started_at=datetime.now(timezone.utc).isoformat(),
                finished_at=datetime.now(timezone.utc).isoformat(),
                metrics_json=json.dumps(metrics),
                config_json=json.dumps(
                    {
                        "market_type_for_roi": market_type_for_roi,
                        "require_official_for_calibration": require_official_for_calibration,
                    }
                ),
                data_tier_note=note,
            )
            self.session.add(run)
            self.session.flush()
            for mid, cutoff, pred, actual in row_payloads:
                self.session.add(
                    m.BacktestRow(
                        backtest_id=run.id,
                        match_id=mid,
                        feature_cutoff=cutoff,
                        predicted_json=json.dumps(pred),
                        actual_json=json.dumps(actual),
                    )
                )
            self.session.commit()
            bid = run.id

        return BacktestServiceResult(
            backtest_id=bid,
            model_version=self.model_version,
            metrics=metrics,
            n_rows=len(observations),
            data_tier_note=note,
            message="ok",
        )

    def _roi_selection(
        self, match_id: int, probs: dict[str, float], market_type: str
    ) -> tuple[Optional[str], Optional[float]]:
        """Pick max-prob selection if odds exist; else None (ROI optional)."""
        pick = max(probs.items(), key=lambda kv: kv[1])[0]
        odd = self.session.scalar(
            select(m.Odds).where(
                m.Odds.match_id == match_id,
                m.Odds.market_type == market_type,
                m.Odds.play_type == "1x2",
                m.Odds.selection_key == pick,
            )
        )
        if odd is None:
            return None, None
        return pick, float(odd.odds_decimal)


def _actual_1x2(hg: int, ag: int) -> str:
    if hg > ag:
        return "H"
    if hg < ag:
        return "A"
    return "D"
