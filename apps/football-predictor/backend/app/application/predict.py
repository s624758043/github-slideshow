"""PredictMatch use case — orchestrates domain pure functions + persistence."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier
from app.application.completeness import AssessCompleteness
from app.domain.hashing import input_hash
from app.domain.htft import baseline_independent_product, independent_htft
from app.domain.markets import (
    handicap_three_way_probs,
    one_x_two_from_matrix,
    score_probs,
    total_goals_probs,
)
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.league_scope import bind_calibration, family_for_league
from app.domain.strength import MatchSample, build_venue_index, estimate_league_priors, expected_goals
from app.domain.upset import compute_upset_metrics
from app.infrastructure import models as m

DEFAULT_MODEL_VERSION = "poisson-dc-0.3.0"
DEFAULT_PARAMS = {
    "rho": -0.05,
    "kappa": 5.0,
    "alpha_ht": 0.45,
    "max_goals": 8,
    "compute_max": 20,
}


@dataclass
class PredictionOutput:
    run_id: int
    match_id: int
    model_version: str
    input_hash: str
    feature_cutoff: str
    sandbox: bool
    lambda_home: float
    lambda_away: float
    lambda_home_ht: float
    lambda_away_ht: float
    home_sample_size: int
    away_sample_size: int
    one_x_two: dict[str, float]
    totals: dict[str, float]
    scores_top: dict[str, float]
    handicap: dict[str, float]
    htft: dict[str, float]
    htft_baseline: dict[str, float]
    upset: dict[str, Any]
    matrix_total: float
    research_only: bool
    notes: list[str]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class PredictMatch:
    def __init__(
        self,
        session: Session,
        *,
        model_version: str = DEFAULT_MODEL_VERSION,
        params: Optional[dict[str, Any]] = None,
    ) -> None:
        self.session = session
        self.model_version = model_version
        self.params = {**DEFAULT_PARAMS, **(params or {})}

    def predict(self, match_id: int, *, sandbox: bool = False) -> PredictionOutput:
        match = self.session.get(m.Match, match_id)
        if match is None:
            raise ValueError(f"match {match_id} not found")

        notes: list[str] = []
        completeness = AssessCompleteness(self.session).assess(match_id)
        research_only = False
        if match.data_tier == DataTier.SIMULATED.value or sandbox:
            research_only = True
            notes.append("simulated/sandbox: research probabilities only; no formal value conclusion")
        if not completeness.passed:
            research_only = True
            notes.append("incomplete data: probabilities may be research-only")

        feature_cutoff = match.kickoff_at
        league_id, league_code = self._match_league(match)
        # Structural defaults stay unfitted. A pack fitted on another league is refused.
        self.params = bind_calibration(league_code or "UNSCOPED", self.params)
        if league_id is None:
            league_rows = []
            notes.append("no league on this match: prior is the unfitted structural default, not other leagues")
        else:
            league_rows = self._league_results_before(feature_cutoff, league_id)
            notes.append(f"league prior uses only {league_code} matches before kickoff")
        family = family_for_league(league_code)
        if family:
            notes.append(
                f"{family} is not fitted; half-time reversal rates are descriptive and are not parameters"
            )
        priors = estimate_league_priors([(r[0], r[1]) for r in league_rows])

        home_samples = self._team_samples(match.home_team_id, feature_cutoff, league_id)
        away_samples = self._team_samples(match.away_team_id, feature_cutoff, league_id)
        home_idx = build_venue_index(
            str(match.home_team_id),
            "home",
            home_samples,
            league_mu=priors.mu,
            kappa=float(self.params["kappa"]),
        )
        away_idx = build_venue_index(
            str(match.away_team_id),
            "away",
            away_samples,
            league_mu=priors.mu,
            kappa=float(self.params["kappa"]),
        )

        lh, la = expected_goals(home_idx, away_idx, league_mu=priors.mu)
        matrix = build_dixon_coles_matrix(
            lh,
            la,
            rho=float(self.params["rho"]),
            max_goals=int(self.params["max_goals"]),
            compute_max=int(self.params["compute_max"]),
        )
        ox = one_x_two_from_matrix(matrix)
        line = match.handicap_line if match.handicap_line is not None else 0.0
        hc = handicap_three_way_probs(matrix, float(line))
        totals = total_goals_probs(matrix)
        scores = score_probs(matrix)

        htft = independent_htft(
            lh,
            la,
            rho=float(self.params["rho"]),
            alpha_ht=float(self.params["alpha_ht"]),
        )
        baseline = baseline_independent_product(
            {"H": ox.home, "D": ox.draw, "A": ox.away},  # crude HT proxy for contrast only
            {"H": ox.home, "D": ox.draw, "A": ox.away},
        )
        # Better HT 1x2 from ht lambdas for upset
        ht_mat = build_dixon_coles_matrix(
            htft.lambda_home_ht,
            htft.lambda_away_ht,
            rho=float(self.params["rho"]),
            max_goals=6,
            compute_max=6,
        )
        ht_ox = one_x_two_from_matrix(ht_mat)
        upset = compute_upset_metrics(
            ox,
            handicap_line=float(line),
            handicap_probs=hc,
            ht_1x2={"H": ht_ox.home, "D": ht_ox.draw, "A": ht_ox.away},
            htft_probs=htft.probs,
        )

        payload = {
            "match_id": match_id,
            "home_team_id": match.home_team_id,
            "away_team_id": match.away_team_id,
            "kickoff_at": match.kickoff_at,
            "handicap_line": line,
            "lambda_home": lh,
            "lambda_away": la,
            "home_attack": home_idx.attack_index,
            "home_defense": home_idx.defense_index,
            "away_attack": away_idx.attack_index,
            "away_defense": away_idx.defense_index,
            "home_sample_size": home_idx.sample_size,
            "away_sample_size": away_idx.sample_size,
            "params": self.params,
            "model_version": self.model_version,
            "feature_cutoff": feature_cutoff,
        }
        ih = input_hash(payload)

        self._ensure_model_version()
        self._persist_indices(match, home_idx, away_idx, feature_cutoff)

        sandbox_flag = 1 if (sandbox or match.data_tier == DataTier.SIMULATED.value) else 0
        existing = self.session.scalar(
            select(m.PredictionRun).where(
                m.PredictionRun.match_id == match_id,
                m.PredictionRun.model_version == self.model_version,
                m.PredictionRun.input_hash == ih,
                m.PredictionRun.sandbox == sandbox_flag,
            )
        )
        if existing:
            run = existing
        else:
            run = m.PredictionRun(
                match_id=match_id,
                model_version=self.model_version,
                feature_cutoff=feature_cutoff,
                input_hash=ih,
                lambda_home=lh,
                lambda_away=la,
                lambda_home_ht=htft.lambda_home_ht,
                lambda_away_ht=htft.lambda_away_ht,
                created_at=datetime.now(timezone.utc).isoformat(),
                sandbox=sandbox_flag,
            )
            self.session.add(run)
            self.session.flush()
            self._persist_matrix(run.id, matrix)
            self._persist_markets(run.id, ox, totals, hc, htft.probs, line)
            self._persist_upset(run.id, upset)
            self.session.commit()

        # Top score lines excluding other
        score_items = {k: v for k, v in scores.items() if k != "other"}
        top = dict(sorted(score_items.items(), key=lambda kv: kv[1], reverse=True)[:10])
        top["other"] = scores["other"]

        return PredictionOutput(
            run_id=run.id,
            match_id=match_id,
            model_version=self.model_version,
            input_hash=ih,
            feature_cutoff=feature_cutoff,
            sandbox=bool(sandbox_flag),
            lambda_home=lh,
            lambda_away=la,
            lambda_home_ht=htft.lambda_home_ht,
            lambda_away_ht=htft.lambda_away_ht,
            home_sample_size=home_idx.sample_size,
            away_sample_size=away_idx.sample_size,
            one_x_two={"H": ox.home, "D": ox.draw, "A": ox.away},
            totals=totals,
            scores_top=top,
            handicap=hc,
            htft=htft.probs,
            htft_baseline=baseline.probs,
            upset={
                "favorite_side": upset.favorite_side,
                "underdog_win": upset.underdog_win,
                "favorite_not_win": upset.favorite_not_win,
                "favorite_drop_points": upset.favorite_drop_points,
                "handicap_upset": upset.handicap_upset,
                "ht_upset": upset.ht_upset,
                "htft_reverse": upset.htft_reverse,
            },
            matrix_total=matrix.total_probability(),
            research_only=research_only,
            notes=notes,
        )

    def _match_league(self, match: m.Match) -> tuple[Optional[int], str]:
        if not match.season_id:
            return None, ""
        season = self.session.get(m.Season, match.season_id)
        if season is None or season.league_id is None:
            return None, ""
        league = self.session.get(m.League, season.league_id)
        return season.league_id, league.code if league else ""

    def _league_results_before(self, cutoff: str, league_id: int) -> list[tuple[int, int]]:
        rows = self.session.execute(
            select(m.MatchResult.ft_home_goals, m.MatchResult.ft_away_goals)
            .join(m.Match, m.Match.id == m.MatchResult.match_id)
            .join(m.Season, m.Season.id == m.Match.season_id)
            .where(m.Match.kickoff_at < cutoff, m.Season.league_id == league_id)
        ).all()
        return [(int(a), int(b)) for a, b in rows]

    def _team_samples(
        self, team_id: int, cutoff: str, league_id: Optional[int]
    ) -> list[MatchSample]:
        samples: list[MatchSample] = []
        if league_id is None:
            return samples
        home_rows = self.session.execute(
            select(m.MatchResult.ft_home_goals, m.MatchResult.ft_away_goals)
            .join(m.Match, m.Match.id == m.MatchResult.match_id)
            .join(m.Season, m.Season.id == m.Match.season_id)
            .where(
                m.Match.home_team_id == team_id,
                m.Match.kickoff_at < cutoff,
                m.Season.league_id == league_id,
            )
        ).all()
        for hg, ag in home_rows:
            samples.append(MatchSample(team_goals=int(hg), opp_goals=int(ag), venue="home"))
        away_rows = self.session.execute(
            select(m.MatchResult.ft_home_goals, m.MatchResult.ft_away_goals)
            .join(m.Match, m.Match.id == m.MatchResult.match_id)
            .join(m.Season, m.Season.id == m.Match.season_id)
            .where(
                m.Match.away_team_id == team_id,
                m.Match.kickoff_at < cutoff,
                m.Season.league_id == league_id,
            )
        ).all()
        for hg, ag in away_rows:
            samples.append(MatchSample(team_goals=int(ag), opp_goals=int(hg), venue="away"))
        return samples

    def _ensure_model_version(self) -> None:
        row = self.session.scalar(
            select(m.ModelVersion).where(m.ModelVersion.version_tag == self.model_version)
        )
        if row:
            return
        # Concurrent UI/StrictMode calls may race on unique version_tag.
        from sqlalchemy.exc import IntegrityError

        try:
            with self.session.begin_nested():
                self.session.add(
                    m.ModelVersion(
                        version_tag=self.model_version,
                        algo="poisson_dc",
                        param_json=json.dumps(self.params),
                        created_at=datetime.now(timezone.utc).isoformat(),
                        notes="M2 core engine",
                    )
                )
                self.session.flush()
        except IntegrityError:
            self.session.expire_all()
            existing = self.session.scalar(
                select(m.ModelVersion).where(
                    m.ModelVersion.version_tag == self.model_version
                )
            )
            if existing is None:
                raise

    def _persist_indices(self, match: m.Match, home_idx, away_idx, as_of: str) -> None:
        for team_id, idx, side in (
            (match.home_team_id, home_idx, "home"),
            (match.away_team_id, away_idx, "away"),
        ):
            existing = self.session.scalar(
                select(m.TeamVenueIndexRow).where(
                    m.TeamVenueIndexRow.team_id == team_id,
                    m.TeamVenueIndexRow.venue_side == side,
                    m.TeamVenueIndexRow.as_of == as_of,
                    m.TeamVenueIndexRow.model_version == self.model_version,
                )
            )
            if existing:
                existing.sample_size = idx.sample_size
                existing.attack_index = idx.attack_index
                existing.defense_index = idx.defense_index
                existing.prior_strength = idx.prior_strength
            else:
                self.session.add(
                    m.TeamVenueIndexRow(
                        team_id=team_id,
                        venue_side=side,
                        as_of=as_of,
                        sample_size=idx.sample_size,
                        attack_index=idx.attack_index,
                        defense_index=idx.defense_index,
                        prior_strength=idx.prior_strength,
                        model_version=self.model_version,
                    )
                )

    def _persist_matrix(self, run_id: int, matrix) -> None:
        for i, j, p in matrix.iter_cells():
            self.session.add(
                m.PredictionScoreCell(
                    run_id=run_id, home_goals=i, away_goals=j, is_tail=0, prob=p
                )
            )
        self.session.add(
            m.PredictionScoreCell(
                run_id=run_id, home_goals=9, away_goals=9, is_tail=1, prob=matrix.tail_prob
            )
        )

    def _persist_markets(self, run_id, ox, totals, hc, htft, line) -> None:
        for key, val in (("H", ox.home), ("D", ox.draw), ("A", ox.away)):
            self.session.add(
                m.PredictionMarket(
                    run_id=run_id, play_type="1x2", selection_key=key, handicap_line=None, prob=val
                )
            )
        for key, val in totals.items():
            self.session.add(
                m.PredictionMarket(
                    run_id=run_id,
                    play_type="total_goals",
                    selection_key=key,
                    handicap_line=None,
                    prob=val,
                )
            )
        for key, val in hc.items():
            self.session.add(
                m.PredictionMarket(
                    run_id=run_id,
                    play_type="handicap",
                    selection_key=key,
                    handicap_line=line,
                    prob=val,
                )
            )
        for key, val in htft.items():
            self.session.add(
                m.PredictionMarket(
                    run_id=run_id, play_type="htft", selection_key=key, handicap_line=None, prob=val
                )
            )

    def _persist_upset(self, run_id: int, upset) -> None:
        self.session.add(
            m.UpsetMetricRow(
                run_id=run_id,
                favorite_side=upset.favorite_side,
                underdog_win=upset.underdog_win,
                favorite_not_win=upset.favorite_not_win,
                favorite_drop_points=upset.favorite_drop_points,
                handicap_upset=upset.handicap_upset,
                ht_upset=upset.ht_upset,
                htft_reverse=upset.htft_reverse,
            )
        )
