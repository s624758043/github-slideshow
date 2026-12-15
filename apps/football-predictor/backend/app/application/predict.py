"""PredictMatch use case — orchestrates domain pure functions + persistence."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.dtos import DataTier
from app.application.completeness import AssessCompleteness
from app.domain.hashing import input_hash
from app.domain.htft import baseline_independent_product, independent_htft
from app.domain.markets import (
    handicap_three_way_probs,
    jc_correct_score_probs,
    one_x_two_from_matrix,
    score_probs,
    temperature_scale_1x2,
    total_goals_probs,
)
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.score_output import publish as publish_score_output
from app.domain.strength import (
    ATTACK_CONTRAST,
    DAY_DECAY_HALF_LIFE,
    MATCH_DECAY_HALF_LIFE,
    SEASON_WINDOW,
    MatchSample,
    build_prekick_index,
    build_weighted_prekick_index,
    canonical_season_name,
    day_decay_weight,
    estimate_league_priors,
    expected_goals,
    open_seasons,
)
from app.domain.upset import compute_upset_metrics
from app.infrastructure import models as m

LEGACY_MODEL_VERSION = "poisson-dc-0.4.3"
DEFAULT_MODEL_VERSION = "poisson-dc-0.4.4"
DEFAULT_PARAMS = {
    "rho": -0.05,
    "kappa": 5.0,
    # Shrinkage on pre-kickoff goals for and against. Same weight as (n*rate + k*league) / (n+k).
    # 10 is the one-step grid point that lowered log loss and raised the 0-1/2-3/4+ hit rate
    # on historical matches the model can score. Rho and temperature stay at the previous values.
    "poisson_k": 10.0,
    # After the attack × defense product, multiply home λ by (home attack / away attack) ** ε
    # and away λ by the inverse. 0.093 is the full-eligible minimum. On the 19964-match gate
    # it lowers log loss by more than two standard errors and does not cut the 0-1/2-3/4+ hits.
    "attack_contrast": ATTACK_CONTRAST,
    # Pre-kickoff attack and defense decay by matches ago. The latest match has
    # weight 1, and the match j ago has weight 2**(-j/half_life). Shrinkage uses
    # the weight sum instead of the match count. 47.41 is the lowest full-sample
    # log loss on a 0.01-match grid that clears the 19964-match gate.
    "match_half_life": MATCH_DECAY_HALF_LIFE,
    "max_goals": 8,
    "compute_max": 20,
    # 开球前同联赛全部已赛（主客场都算）至少需要的场次；不足 → NO_PROBABILITY
    "min_venue_samples": 3,
    # 同联赛历史赛果少于此数时回退到全库先验，并记录原因
    "min_league_matches": 30,
    # 带半场比分的历史赛果少于此数时，半全场 NOT_AVAILABLE（不拼造）
    "min_ht_samples": 30,
    # 仅作用于胜平负三项的温度；1.0 = 不校准
    "temperature_1x2": 1.0,
}

PROB_OK = "OK"
NO_PROBABILITY = "NO_PROBABILITY"
NOT_AVAILABLE = "NOT_AVAILABLE"
DISTRIBUTION_BASIS = (
    "比分和总进球的 published 给出整张分布里概率最高的若干格、最大格与次格的百分点差，以及 P(0) 到 P(5+)、0–1、2–3、4+、期望和众数；负二项与独立泊松并排，不替换泊松概率，最大格不是推荐比分。"
    "竞彩胜平负、让球、比分 31 项、总进球 0–7+ 仍来自同一 Dixon-Coles full_grid；"
    "让球用 0–max_goals 截断网格 + 尾部代理比分 (9,9) 结算，与 full_grid 可有约 0.1–0.3pp 差；"
    "半全场是同 λ 的独立半场+下半场模型，不是主矩阵边际，全场边际与胜平负可有约 1pp 差；"
    "one_x_two_calibrated 只对胜平负三项做温度缩放，不改比分格；T=1 表示未校准占位"
)
HANDICAP_NOTE = (
    "让球：0–8 截断网格 + 尾部代理 (9,9)；-1 盘下尾部整块算让负，相对 full_grid 略偏让负"
)
HTFT_MODEL_NOTE = (
    "半全场：同 λ 的独立半场+下半场模型（α·λ 半场 + 状态相关下半场增量），"
    "不是主比分矩阵的边际；全场边际与胜平负可有约 1 个百分点差"
)
MODEL_MARKET_DIVERGENCE = "MODEL_MARKET_DIVERGENCE"
STALE_LAMBDA = "STALE_LAMBDA"
DIVERGENCE_THRESHOLD = 0.20
STALE_LAMBDA_DAYS = 60
RESEARCH_ONLY = "RESEARCH_ONLY"



@dataclass
class PredictionOutput:
    run_id: Optional[int]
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
    probability_status: str = PROB_OK
    probability_reason: Optional[str] = None
    handicap_line: Optional[float] = None
    correct_score: dict[str, float] = field(default_factory=dict)
    one_x_two_calibrated: dict[str, Any] = field(default_factory=dict)
    distribution_basis: str = DISTRIBUTION_BASIS
    htft_status: str = PROB_OK
    htft_reason: Optional[str] = None
    param_selection: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    handicap_note: str = HANDICAP_NOTE
    htft_model_note: str = HTFT_MODEL_NOTE
    published: dict[str, Any] = field(default_factory=dict)

    def market_probs(self, play_type: str) -> Optional[dict[str, float]]:
        """Raw-joint-distribution probabilities for one play; None when unavailable."""
        if self.probability_status != PROB_OK:
            return None
        if play_type == "htft" and self.htft_status != PROB_OK:
            return None
        return {
            "1x2": self.one_x_two,
            "handicap": self.handicap,
            "total_goals": self.totals,
            "correct_score": self.correct_score,
            "htft": self.htft,
        }.get(play_type)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _calendar_gap(earlier: str, later: str) -> int:
    gap = (date.fromisoformat(later) - date.fromisoformat(earlier)).days
    if gap < 1:
        raise ValueError("match dates are not strictly ordered")
    return gap


def _team_window(before, seasons: set[str], team_id: int, cutoff: str, half_life: float):
    samples: list[MatchSample] = []
    weights: list[float] = []
    for row in before:
        if row[4] not in seasons:
            continue
        if row[2] == team_id:
            sample = MatchSample(row[5], row[6], "home", match_date=row[1])
        elif row[3] == team_id:
            sample = MatchSample(row[6], row[5], "away", match_date=row[1])
        else:
            continue
        samples.append(sample)
        weights.append(day_decay_weight(_calendar_gap(row[1], cutoff), half_life))
    return samples, weights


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

        use_days = self.model_version == DEFAULT_MODEL_VERSION
        league_id = self._league_id(match)
        if use_days:
            # Kept off the shared 0.4.3 parameter dict so that version's input hash stays put.
            self.params.setdefault("day_half_life", DAY_DECAY_HALF_LIFE)
            self.params.setdefault("season_window", SEASON_WINDOW)
            feature_cutoff = match.match_date or ""
            league_rows, selection, priors, home_idx, away_idx = self._day_window(match, feature_cutoff)
        else:
            feature_cutoff = match.kickoff_at
            selection = self._select_prior_pool(league_id, feature_cutoff)
            league_rows = selection.pop("_rows")
            priors = estimate_league_priors([(r[0], r[1]) for r in league_rows])
            selection["league_mu"] = priors.mu
            selection["league_home_gpg"] = priors.home_gpg
            selection["league_away_gpg"] = priors.away_gpg
            poisson_k = float(self.params.get("poisson_k", self.params["kappa"]))
            half_life = float(self.params["match_half_life"])
            selection["poisson_k"] = poisson_k
            selection["match_half_life"] = half_life

            home_samples = self._team_samples(match.home_team_id, feature_cutoff, league_id)
            away_samples = self._team_samples(match.away_team_id, feature_cutoff, league_id)
            home_idx = build_prekick_index(
                str(match.home_team_id),
                "home",
                home_samples,
                league_mu=priors.mu,
                poisson_k=poisson_k,
                match_half_life=half_life,
            )
            away_idx = build_prekick_index(
                str(match.away_team_id),
                "away",
                away_samples,
                league_mu=priors.mu,
                poisson_k=poisson_k,
                match_half_life=half_life,
            )
        line = match.handicap_line if match.handicap_line is not None else 0.0

        min_venue = int(self.params["min_venue_samples"])
        ext = self._external_lambda(match.id)
        own_reason: Optional[str] = None
        if use_days:
            home_n = int(selection["home_history_n"])
            away_n = int(selection["away_history_n"])
        else:
            home_n = home_idx.sample_size
            away_n = away_idx.sample_size
        if selection["pool"] != "league":
            own_reason = selection["reason"]
        elif home_n < min_venue or away_n < min_venue:
            own_reason = (
                f"主队开球前样本 {home_n}、客队开球前样本 {away_n}，"
                f"低于门槛 {min_venue}（同联赛主客场都计入）；不用联赛均值冒充球队概率"
            )
        if ext is not None:
            lh, la = float(ext.lambda_home), float(ext.lambda_away)
            selection["lambda_source"] = "external"
            selection["external_model_tag"] = ext.model_tag
            selection["external_source"] = ext.source_name
            selection["external_collected_at"] = ext.collected_at
            selection["lambda_reason"] = (
                f"使用外部冻结 λ（{ext.model_tag}，{ext.source_name}）；本系统未对其回测"
                + (f"；本系统自有模型不可用：{own_reason}" if own_reason else "")
            )
            notes.append("external lambda: research only until backtested in this system")
            research_only = True
        elif own_reason is not None:
            return self._no_probability(
                match, feature_cutoff, home_idx, away_idx, selection, own_reason, notes, line
            )
        else:
            contrast = float(self.params["attack_contrast"])
            lh, la = expected_goals(
                home_idx,
                away_idx,
                league_home=priors.home_gpg,
                league_away=priors.away_gpg,
                attack_contrast=contrast,
            )
            selection["lambda_source"] = "own_model"
            selection["attack_contrast"] = contrast
            if use_days:
                day_h = float(selection["day_half_life"])
                selection["lambda_reason"] = (
                    "同联赛主客场均 × 该队比赛日之前的攻防。最近 "
                    f"{int(selection['season_window'])} 个赛季，权重 2^(-t/{day_h:g})，"
                    "t 是比赛日整天差。收缩用权重和、先验 poisson_k。不叠场次半衰期。"
                    f"再乘攻强对比 (主攻/客攻)^{contrast:.3f}"
                )
            else:
                selection["lambda_reason"] = (
                    "同联赛主客场均 × 该队开球前攻防。攻防按比赛场次衰减，半衰期 "
                    f"{float(self.params['match_half_life']):g} 场，最近一场权重 1，收缩用权重和、先验 poisson_k。"
                    f"再乘攻强对比 (主攻/客攻)^{contrast:.3f}"
                )

        matrix = build_dixon_coles_matrix(
            lh,
            la,
            rho=float(self.params["rho"]),
            max_goals=int(self.params["max_goals"]),
            compute_max=int(self.params["compute_max"]),
        )
        ox = one_x_two_from_matrix(matrix)
        raw_1x2 = {"H": ox.home, "D": ox.draw, "A": ox.away}
        temperature = float(self.params["temperature_1x2"])
        calibrated = {
            "method": "none" if temperature == 1.0 else "temperature",
            "temperature": temperature,
            "applies_to": "1x2 only",
            "calibrated": temperature != 1.0,
            "label": (
                "未校准（T=1，占位）"
                if temperature == 1.0
                else f"温度校准后胜平负（T={temperature:g}，只作用于三项）"
            ),
            "probs": temperature_scale_1x2(raw_1x2, temperature),
        }
        warnings = self._lambda_warnings(match, ext, raw_1x2)
        notes.extend(warnings)
        hc = handicap_three_way_probs(matrix, float(line))
        totals = total_goals_probs(matrix)
        scores = score_probs(matrix)
        jc_scores = jc_correct_score_probs(matrix)

        ht_rows = [r for r in league_rows if r[2] is not None and r[3] is not None]
        min_ht = int(self.params["min_ht_samples"])
        n_ht = len(ht_rows)
        sum_ft = sum(r[0] + r[1] for r in ht_rows)
        sum_ht = sum(r[2] + r[3] for r in ht_rows)
        ht_source = "league_results"
        if n_ht < min_ht and league_id is not None:
            pri = self.session.scalar(
                select(m.LeagueHtPrior).where(m.LeagueHtPrior.league_id == league_id)
            )
            if pri is not None and pri.n_matches >= min_ht:
                n_ht, sum_ft, sum_ht = pri.n_matches, pri.sum_ft_goals, pri.sum_ht_goals
                ht_source = f"league_ht_prior:{pri.source_name}"
        htft_status, htft_reason = PROB_OK, None
        htft_probs: dict[str, float] = {}
        alpha_ht: Optional[float] = None
        lh_ht = la_ht = 0.0
        ht_1x2: Optional[dict[str, float]] = None
        if n_ht < min_ht or sum_ft <= 0:
            htft_status = NOT_AVAILABLE
            htft_reason = (
                f"同联赛带半场比分的赛果 {n_ht} 场，低于门槛 {min_ht}；不拼造半全场概率"
            )
        else:
            alpha_ht = min(max(sum_ht / sum_ft, 0.30), 0.60)
            htft = independent_htft(
                lh,
                la,
                rho=float(self.params["rho"]),
                alpha_ht=alpha_ht,
            )
            htft_probs = htft.probs
            lh_ht, la_ht = htft.lambda_home_ht, htft.lambda_away_ht
            ht_mat = build_dixon_coles_matrix(
                lh_ht,
                la_ht,
                rho=float(self.params["rho"]),
                max_goals=6,
                compute_max=6,
            )
            ht_ox = one_x_two_from_matrix(ht_mat)
            ht_1x2 = {"H": ht_ox.home, "D": ht_ox.draw, "A": ht_ox.away}
        selection["ht_samples"] = n_ht
        selection["ht_source"] = ht_source
        selection["alpha_ht"] = alpha_ht

        baseline = baseline_independent_product(raw_1x2, raw_1x2)
        upset = compute_upset_metrics(
            ox,
            handicap_line=float(line),
            handicap_probs=hc,
            ht_1x2=ht_1x2,
            htft_probs=htft_probs or None,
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
            "param_selection": selection,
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
                lambda_home_ht=lh_ht,
                lambda_away_ht=la_ht,
                created_at=datetime.now(timezone.utc).isoformat(),
                sandbox=sandbox_flag,
            )
            self.session.add(run)
            self.session.flush()
            self._persist_matrix(run.id, matrix)
            self._persist_markets(run.id, ox, totals, hc, htft_probs, line, jc_scores)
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
            lambda_home_ht=lh_ht,
            lambda_away_ht=la_ht,
            home_sample_size=home_idx.sample_size,
            away_sample_size=away_idx.sample_size,
            one_x_two=raw_1x2,
            totals=totals,
            scores_top=top,
            handicap=hc,
            htft=htft_probs,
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
            handicap_line=float(line),
            correct_score=jc_scores,
            one_x_two_calibrated=calibrated,
            htft_status=htft_status,
            htft_reason=htft_reason,
            param_selection=selection,
            warnings=warnings,
            published=publish_score_output(lh, la),
        )

    def _no_probability(
        self, match, feature_cutoff, home_idx, away_idx, selection, reason, notes, line
    ) -> PredictionOutput:
        return PredictionOutput(
            run_id=None,
            match_id=match.id,
            model_version=self.model_version,
            input_hash="",
            feature_cutoff=feature_cutoff,
            sandbox=match.data_tier == DataTier.SIMULATED.value,
            lambda_home=0.0,
            lambda_away=0.0,
            lambda_home_ht=0.0,
            lambda_away_ht=0.0,
            home_sample_size=home_idx.sample_size,
            away_sample_size=away_idx.sample_size,
            one_x_two={},
            totals={},
            scores_top={},
            handicap={},
            htft={},
            htft_baseline={},
            upset={},
            matrix_total=0.0,
            research_only=True,
            notes=notes + [reason],
            probability_status=NO_PROBABILITY,
            probability_reason=reason,
            handicap_line=float(line),
            htft_status=NOT_AVAILABLE,
            htft_reason="无比赛概率",
            param_selection=selection,
        )


    def _lambda_warnings(
        self, match: m.Match, ext: Optional[m.ExternalLambda], raw_1x2: dict[str, float]
    ) -> list[str]:
        """STALE_LAMBDA / MODEL_MARKET_DIVERGENCE — research hints, never buy advice."""
        import re
        from datetime import datetime, timezone

        warnings: list[str] = []
        if ext is not None:
            note = ext.note or ""
            m_last = re.search(r"last=(\d{4}-\d{2}-\d{2})", note)
            if m_last:
                last = datetime.strptime(m_last.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
                kick = datetime.fromisoformat(match.kickoff_at.replace("Z", "+00:00"))
                age = (kick - last).days
                if age > STALE_LAMBDA_DAYS:
                    warnings.append(
                        f"{STALE_LAMBDA}: 外部 λ 最近完场 {m_last.group(1)}，"
                        f"距开球 {age} 天 > {STALE_LAMBDA_DAYS}；状态可能过期"
                    )
        # Market de-vig vs model (1x2 only)
        odds = self.session.scalars(
            select(m.Odds).where(
                m.Odds.match_id == match.id,
                m.Odds.market_type == "jc_sp",
                m.Odds.play_type == "1x2",
            )
        ).all()
        by_sel = {o.selection_key: float(o.odds_decimal) for o in odds if o.odds_decimal}
        if {"H", "D", "A"} <= set(by_sel):
            inv = {k: 1.0 / by_sel[k] for k in "HDA"}
            s_inv = sum(inv.values())
            market = {k: inv[k] / s_inv for k in "HDA"}
            for k in "HDA":
                gap = abs(raw_1x2[k] - market[k])
                if gap > DIVERGENCE_THRESHOLD:
                    warnings.append(
                        f"{MODEL_MARKET_DIVERGENCE}: 胜平负 {k} 模型 {raw_1x2[k]:.3f} "
                        f"vs 去水市场 {market[k]:.3f}，差 {gap:.3f} > {DIVERGENCE_THRESHOLD}；需人工复核"
                    )
                    break
        return warnings

    def _external_lambda(self, match_id: int) -> Optional[m.ExternalLambda]:
        return self.session.scalar(
            select(m.ExternalLambda)
            .where(m.ExternalLambda.match_id == match_id)
            .order_by(m.ExternalLambda.collected_at.desc())
            .limit(1)
        )

    def _day_window(self, match: m.Match, feature_cutoff: str):
        """Last three seasons, weighted by calendar days. Same-day results stay out."""
        league_id = self._league_id(match)
        league = self.session.get(m.League, league_id) if league_id else None
        code = league.code if league else ""
        poisson_k = float(self.params.get("poisson_k", self.params["kappa"]))
        day_h = float(self.params["day_half_life"])
        n_seasons = int(self.params["season_window"])
        dated = self._dated_results(league_id) if league_id else []
        starts = []
        for row in dated:
            starts.append((row[4], row[1]))
        # The fixture itself can open its season even before it has a result.
        if feature_cutoff and match.season_id:
            own_season = self.session.get(m.Season, match.season_id)
            if own_season is not None:
                starts.append(
                    (canonical_season_name(code, own_season.name), feature_cutoff)
                )
        window = set(open_seasons(starts, feature_cutoff, n_seasons)) if feature_cutoff else set()
        before = [row for row in dated if feature_cutoff and row[1] < feature_cutoff]
        window_rows = [row for row in before if row[4] in window]
        weights = [
            day_decay_weight(_calendar_gap(row[1], feature_cutoff), day_h) for row in window_rows
        ]
        priors = estimate_league_priors([(row[5], row[6]) for row in window_rows], weights or None)
        league_rows = [
            (row[5], row[6], row[7], row[8]) for row in before
        ]
        home_samples, home_weights = _team_window(before, window, match.home_team_id, feature_cutoff, day_h)
        away_samples, away_weights = _team_window(before, window, match.away_team_id, feature_cutoff, day_h)
        home_idx = build_weighted_prekick_index(
            str(match.home_team_id),
            "home",
            home_samples,
            home_weights,
            league_mu=priors.mu,
            poisson_k=poisson_k,
        )
        away_idx = build_weighted_prekick_index(
            str(match.away_team_id),
            "away",
            away_samples,
            away_weights,
            league_mu=priors.mu,
            poisson_k=poisson_k,
        )
        min_league = int(self.params["min_league_matches"])
        n_league = len(before)
        ok = n_league >= min_league
        selection = {
            "pool": "league" if ok else "insufficient",
            "league_code": code or None,
            "n_matches": n_league,
            "min_league_matches": min_league,
            "reason": (
                f"同联赛 {code} 赛前赛果 {n_league} 场 ≥ {min_league}"
                if ok
                else f"同联赛 {code or '未知'} 赛前赛果 {n_league} 场 < {min_league}；"
                "禁止跨联赛/换同义键凑样本"
            ),
            "league_mu": priors.mu,
            "league_home_gpg": priors.home_gpg,
            "league_away_gpg": priors.away_gpg,
            "poisson_k": poisson_k,
            "day_half_life": day_h,
            "season_window": n_seasons,
            "cutoff": "match_date",
            "home_history_n": sum(1 for row in before if row[2] == match.home_team_id or row[3] == match.home_team_id),
            "away_history_n": sum(1 for row in before if row[2] == match.away_team_id or row[3] == match.away_team_id),
        }
        return league_rows, selection, priors, home_idx, away_idx

    def _dated_results(self, league_id: Optional[int]) -> list[tuple]:
        """Finished matches with a calendar day. Row is id, date, home, away, season, goals."""
        if league_id is None:
            return []
        q = (
            select(
                m.Match.id,
                m.Match.match_date,
                m.Match.home_team_id,
                m.Match.away_team_id,
                m.Season.name,
                m.MatchResult.ft_home_goals,
                m.MatchResult.ft_away_goals,
                m.MatchResult.ht_home_goals,
                m.MatchResult.ht_away_goals,
            )
            .join(m.Match, m.Match.id == m.MatchResult.match_id)
            .join(m.Season, m.Season.id == m.Match.season_id)
            .where(m.Season.league_id == league_id, m.Match.match_date.is_not(None))
        )
        league = self.session.get(m.League, league_id)
        code = league.code if league else ""
        rows = []
        for match_id, match_day, home_id, away_id, season_name, hg, ag, hth, hta in self.session.execute(q).all():
            rows.append(
                (
                    int(match_id),
                    str(match_day),
                    int(home_id),
                    int(away_id),
                    canonical_season_name(code, str(season_name)),
                    int(hg),
                    int(ag),
                    None if hth is None else int(hth),
                    None if hta is None else int(hta),
                )
            )
        rows.sort(key=lambda row: (row[1], row[0]))
        return rows

    def _league_id(self, match: m.Match) -> Optional[int]:
        if not match.season_id:
            return None
        season = self.session.get(m.Season, match.season_id)
        return season.league_id if season else None

    def _select_prior_pool(self, league_id: Optional[int], cutoff: str) -> dict[str, Any]:
        """Same-league history only. No cross-league or alias fallback: short pool → NO_PROBABILITY."""
        min_league = int(self.params["min_league_matches"])
        league_rows = self._league_results_before(cutoff, league_id) if league_id else []
        league = self.session.get(m.League, league_id) if league_id else None
        code = league.code if league else None
        ok = len(league_rows) >= min_league
        return {
            "pool": "league" if ok else "insufficient",
            "league_code": code,
            "n_matches": len(league_rows),
            "min_league_matches": min_league,
            "reason": (
                f"同联赛 {code} 赛前赛果 {len(league_rows)} 场 ≥ {min_league}"
                if ok
                else f"同联赛 {code or '未知'} 赛前赛果 {len(league_rows)} 场 < {min_league}；"
                "禁止跨联赛/换同义键凑样本"
            ),
            "_rows": league_rows,
        }

    def _league_results_before(
        self, cutoff: str, league_id: Optional[int]
    ) -> list[tuple[int, int, Optional[int], Optional[int]]]:
        q = (
            select(
                m.MatchResult.ft_home_goals,
                m.MatchResult.ft_away_goals,
                m.MatchResult.ht_home_goals,
                m.MatchResult.ht_away_goals,
            )
            .join(m.Match, m.Match.id == m.MatchResult.match_id)
            .where(m.Match.kickoff_at < cutoff)
        )
        if league_id is not None:
            q = q.join(m.Season, m.Season.id == m.Match.season_id).where(
                m.Season.league_id == league_id
            )
        rows = self.session.execute(q).all()
        return [
            (int(a), int(b), None if c is None else int(c), None if d is None else int(d))
            for a, b, c, d in rows
        ]

    def _team_samples(
        self, team_id: int, cutoff: str, league_id: Optional[int]
    ) -> list[MatchSample]:
        """Oldest first. The decay treats the last sample as the most recent match."""
        events: list[tuple[str, int, MatchSample]] = []
        for venue, team_col in (("home", m.Match.home_team_id), ("away", m.Match.away_team_id)):
            q = (
                select(
                    m.Match.kickoff_at,
                    m.Match.id,
                    m.MatchResult.ft_home_goals,
                    m.MatchResult.ft_away_goals,
                )
                .join(m.Match, m.Match.id == m.MatchResult.match_id)
                .where(team_col == team_id, m.Match.kickoff_at < cutoff)
            )
            if league_id is not None:
                q = q.join(m.Season, m.Season.id == m.Match.season_id).where(
                    m.Season.league_id == league_id
                )
            for kickoff, match_id, hg, ag in self.session.execute(q).all():
                if venue == "home":
                    sample = MatchSample(team_goals=int(hg), opp_goals=int(ag), venue="home")
                else:
                    sample = MatchSample(team_goals=int(ag), opp_goals=int(hg), venue="away")
                events.append((str(kickoff), int(match_id), sample))
        events.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in events]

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

    def _persist_markets(self, run_id, ox, totals, hc, htft, line, jc_scores) -> None:
        for key, val in jc_scores.items():
            self.session.add(
                m.PredictionMarket(
                    run_id=run_id,
                    play_type="correct_score",
                    selection_key=key,
                    handicap_line=None,
                    prob=val,
                )
            )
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
