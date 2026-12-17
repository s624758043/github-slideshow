"""Pure evaluation of frozen RC 0.5.0 prediction and settlement records."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from numbers import Real
from statistics import stdev
from typing import Any
from zoneinfo import ZoneInfo

from app.application.rc050_config import ARMS, load_config
from app.application.rc050_inputs import clock


HDA = ("H", "D", "A")
INTERVALS = ("0-1", "2-3", "4+")
HTFT = tuple(half + full for half in HDA for full in HDA)
ELO_MODELS = tuple(ARMS)
DC_REFERENCE = "production_dc"
HTFT_MODELS = ("single_alpha", "dual_alpha", "independent_convolution")
LOSS_METRICS = ("log_loss", "brier", "rps")
COVERAGE_DIMENSIONS = ("country", "league_id", "season_id", "month", "source_name")
MIN_BIN_SAMPLE = 30  # Reporting flag only, not an eligibility gate.
WILSON_Z = 1.959963984540054


@dataclass(frozen=True)
class _Scored:
    probabilities: tuple[float, ...]
    actual: int
    log_loss: float
    brier: float
    rps: float
    top: int
    unique_top: bool

    @property
    def hit(self) -> bool:
        return self.unique_top and self.top == self.actual


def _index(rows: list[dict], name: str) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for row in rows:
        key = row["key"]
        if not isinstance(key, str) or not key:
            raise ValueError(f"{name} key must be a non-empty string")
        if key in result:
            raise ValueError(f"duplicate {name} key: {key!r}")
        result[key] = row
    return result


def _vector(raw: Any, labels: Sequence[str]) -> tuple[float, ...] | None:
    if not isinstance(raw, Mapping) or set(raw) != set(labels):
        return None
    values = tuple(raw[label] for label in labels)
    if any(not isinstance(p, Real) or isinstance(p, bool) or not 0 <= p <= 1 for p in values):
        return None
    if not math.isclose(math.fsum(values), 1.0, rel_tol=0.0, abs_tol=1e-6):
        return None
    return tuple(map(float, values))


def _vectors(
    raw: Any, models: Sequence[str], labels: Sequence[str]
) -> dict[str, tuple[float, ...]]:
    if not isinstance(raw, Mapping):
        return {}
    return {
        model: vector
        for model in models
        if (vector := _vector(raw.get(model), labels)) is not None
    }


def _score(probabilities: tuple[float, ...], actual: int) -> _Scored:
    last = len(probabilities) - 1
    top = max(range(last + 1), key=probabilities.__getitem__)
    return _Scored(
        probabilities=probabilities,
        actual=actual,
        log_loss=-math.log(max(probabilities[actual], 1e-15)),
        brier=math.fsum((p - (i == actual)) ** 2 for i, p in enumerate(probabilities)),
        rps=math.fsum(
            (math.fsum(probabilities[:cutoff + 1]) - (actual <= cutoff)) ** 2
            for cutoff in range(last)
        ),
        top=top,
        unique_top=probabilities.count(probabilities[top]) == 1,
    )


def _goals(row: dict, period: str) -> tuple[tuple[int, int] | None, str | None]:
    values = (row.get(f"{period}_home"), row.get(f"{period}_away"))
    if None in values:
        return None, f"missing_{period}_score"
    if any(
        not isinstance(value, Real) or isinstance(value, bool) or value < 0 or value % 1 != 0
        for value in values
    ):
        return None, f"invalid_{period}_score"
    return (int(values[0]), int(values[1])), None


def _result(goals: tuple[int, int]) -> int:
    home, away = goals
    return 0 if home > away else 1 if home == away else 2


def _target_ht(
    settlement: dict | None, ft: tuple[int, int] | None
) -> tuple[tuple[int, int] | None, str | None]:
    if settlement is None:
        return None, "missing_settlement"
    if supplied_reason := settlement.get("ht_failure_reason"):
        return None, supplied_reason
    ht, reason = _goals(settlement, "ht")
    if ht is not None and ft is not None and any(h > f for h, f in zip(ht, ft)):
        return None, "ht_exceeds_ft_score"
    return ht, reason


def _rate(numerator: float, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _bins(observations: list[tuple[float, bool]], width: int) -> list[dict]:
    buckets: list[list[tuple[float, bool]]] = [[] for _ in range(width)]
    for p, hit in observations:
        buckets[min(int(p * width), width - 1)].append((p, hit))
    result = []
    for i, bucket in enumerate(buckets):
        n = len(bucket)
        hits = sum(hit for _, hit in bucket)
        observed = _rate(hits, n)
        wilson = None
        if observed is not None:
            z2 = WILSON_Z**2
            denominator = 1 + z2 / n
            center = (observed + z2 / (2 * n)) / denominator
            radius = WILSON_Z * math.sqrt(observed * (1 - observed) / n + z2 / (4 * n**2))
            radius /= denominator
            wilson = [max(0.0, center - radius), min(1.0, center + radius)]
        result.append({
            "lower": i / width,
            "upper": (i + 1) / width,
            "n": n,
            "observed_count": hits,
            "mean_probability": _rate(math.fsum(p for p, _ in bucket), n),
            "observed_rate": observed,
            "error_observed_minus_mean": (
                observed - math.fsum(p for p, _ in bucket) / n if n else None
            ),
            "wilson_95": wilson,
            "sample_status": "empty" if not n else "small" if n < MIN_BIN_SAMPLE else "adequate",
        })
    return result


def _losses(rows: list[_Scored]) -> dict:
    # Brier and RPS sum over classes/cutoffs per fixture, then average over fixtures.
    return {
        "n": len(rows),
        **{
            metric: _rate(math.fsum(getattr(row, metric) for row in rows), len(rows))
            for metric in LOSS_METRICS
        },
    }


def _hda_metrics(rows: list[_Scored], bucket_counts) -> dict:
    n = len(rows)
    top = [(row.probabilities[row.top], row.hit) for row in rows]
    by_class = {
        label: [(row.probabilities[i], row.actual == i) for row in rows]
        for i, label in enumerate(HDA)
    }
    contributions = {}
    for i, label in enumerate(HDA):
        actual_losses = [row.log_loss for row in rows if row.actual == i]
        loss_sum = math.fsum(actual_losses)
        contributions[label] = {
            "n": len(actual_losses),
            "actual_share": _rate(len(actual_losses), n),
            "class_log_loss": _rate(loss_sum, len(actual_losses)),
            "weighted_contribution": _rate(loss_sum, n),
        }
    return {
        **_losses(rows),
        "log_loss_by_actual": contributions,
        "calibration": {
            str(width): {
                "by_class": {label: _bins(obs, width) for label, obs in by_class.items()},
                "top_category": _bins(top, width),
                "by_top_class": {
                    label: _bins([obs for row, obs in zip(rows, top)
                                  if row.unique_top and row.top == i], width)
                    for i, label in enumerate(HDA)
                },
            }
            for width in bucket_counts
        },
    }


def _paired(deltas: list[float], *, lower_is_better: bool = True) -> dict:
    n = len(deltas)
    delta = _rate(math.fsum(deltas), n)
    se = stdev(deltas) / math.sqrt(n) if n >= 2 else None
    two_se = 2 * se if se is not None else None
    deterioration = None if delta is None else delta if lower_is_better else -delta
    return {
        "n": n,
        "delta": delta,
        "se": se,
        "two_se": two_se,
        "within_2se": deterioration <= two_se if two_se is not None else None,
    }


def _loss_comparison(candidate: list[_Scored], reference: list[_Scored]) -> dict:
    return {
        metric: _paired([
            getattr(c, metric) - getattr(r, metric) for c, r in zip(candidate, reference, strict=True)
        ])
        for metric in LOSS_METRICS
    }


def _gate(checks: Sequence[dict]) -> dict:
    flags = [check["within_2se"] for check in checks]
    complete = bool(flags) and None not in flags
    return {"complete": complete, "passed": all(flags) if complete else None}


def _coverage_counts(rows: list[dict]) -> dict:
    return {
        "n": len(rows),
        "target_ht_available": sum(row["target_ht_available"] for row in rows),
        "historical_ht_available": sum(row["historical_ht_available"] for row in rows),
        "historical_ht_ready": sum(row["historical_ht_ready"] for row in rows),
        "both_ht_available": sum(
            row["target_ht_available"] and row["historical_ht_available"] for row in rows
        ),
        "status_counts": dict(Counter(row["status"] for row in rows)),
        "failure_reason_counts": dict(Counter(
            row["failure_reason"] for row in rows if row["failure_reason"] is not None
        )),
        "target_failure_reason_counts": dict(Counter(
            row["target_ht_failure_reason"] for row in rows if row["target_ht_failure_reason"]
        )),
        "history_failure_reason_counts": dict(Counter(
            row["historical_ht_failure_reason"] for row in rows if row["historical_ht_failure_reason"]
        )),
        "prediction_coverage_status_counts": dict(Counter(
            row["historical_ht_coverage_status"] for row in rows
            if row["historical_ht_coverage_status"] is not None
        )),
    }


def _group(rows: list[dict], *dimensions: str) -> dict[tuple[str, ...], list[dict]]:
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[dimension] for dimension in dimensions)].append(row)
    return dict(sorted(groups.items()))


def _hda_block(rows: list[dict], bucket_counts) -> dict:
    return {
        "n": len(rows),
        "models": {
            model: _hda_metrics([row["scores"][model] for row in rows], bucket_counts)
            for model in (*ELO_MODELS, DC_REFERENCE)
        },
    }


def _interval_report(rows: list[tuple[str, _Scored]], hda_n: int) -> dict:
    shared = {metric: _paired([0.0] * len(rows)) for metric in LOSS_METRICS}
    return {
        "source": DC_REFERENCE,
        "elo_emits_intervals": False,
        "note": "The only interval forecast is the same frozen production DC forecast for every "
                "Elo variant. Its observed non-regression is structural, not an Elo interval test.",
        "n": len(rows),
        "keys": [key for key, _ in rows],
        "hda_matches_without_valid_intervals": hda_n - len(rows),
        "baseline_hits": sum(scored.hit for _, scored in rows),
        "candidate_specific_hit_test": None,
        "metrics": _losses([scored for _, scored in rows]),
        "shared_dc_paired": shared,
        "two_se_gate": _gate(list(shared.values())),
    }


def _htft_report(rows: list[dict]) -> dict:
    by_model = {model: [row["scores"][model] for row in rows] for model in HTFT_MODELS}
    n = len(rows)
    models = {}
    for model, scored in by_model.items():
        hits = sum(row.hit for row in scored)
        models[model] = {
            "n": n,
            "nll": _rate(math.fsum(row.log_loss for row in scored), n),
            "hits": hits,
            "hit_rate": _rate(hits, n),
        }
    comparisons = []
    for candidate, reference in (
        ("dual_alpha", "single_alpha"),
        ("dual_alpha", "independent_convolution"),
        ("single_alpha", "independent_convolution"),
    ):
        pairs = list(zip(by_model[candidate], by_model[reference], strict=True))
        comparisons.append({
            "candidate": candidate,
            "reference": reference,
            "nll": _paired([c.log_loss - r.log_loss for c, r in pairs]),
            "hit_rate": _paired([c.hit - r.hit for c, r in pairs], lower_is_better=False),
        })
    return {"n": n, "keys": [row["key"] for row in rows], "models": models, "paired": comparisons}


def _fixture_day(fixture, zone):
    return (clock(fixture["kickoff_at"]).astimezone(zone).date()
            if fixture.get("kickoff_at") else date.fromisoformat(fixture["match_date"]))


def _hda_input(prediction, settlement):
    ft, ft_reason = _goals(settlement, "ft") if settlement is not None else (None, "missing_settlement")
    if ft is None:
        return ft, ft_reason, None, ft_reason
    probs = _vectors(prediction.get("elo"), ELO_MODELS, HDA)
    if len(probs) != len(ELO_MODELS):
        return ft, None, None, "missing_or_invalid_elo_probabilities"
    dc = _vector(prediction.get("dc"), HDA)
    if dc is None:
        return ft, None, None, "missing_or_invalid_dc_probabilities"
    return ft, None, probs | {DC_REFERENCE: dc}, None


def thresholds(rules):
    return {key: rules[field] for key, field in
            (("matches", "same_match_min"), ("leagues", "league_min"), ("months", "month_min"))}


def common_coverage(predictions, settlements, *, rules):
    """Pre-seal membership/counts only. No loss, hits, calibration, or model comparison."""
    predicted = _index(predictions, "prediction")
    settled = _index(settlements, "settlement")
    zone = ZoneInfo(rules["timezone"])
    keys, leagues, months = [], set(), set()
    for key, prediction in sorted(predicted.items()):
        _, _, probs, _ = _hda_input(prediction, settled.get(key))
        if probs is not None:
            fixture = prediction["fixture"]
            keys.append(key)
            leagues.add((fixture["country"], fixture["league_id"]))
            months.add(_fixture_day(fixture, zone).isoformat()[:7])
    return keys, {"matches": len(keys), "leagues": len(leagues), "months": len(months)}


def evaluate(predictions: list[dict], settlements: list[dict], *, formal_window_complete: bool,
             rules=None) -> dict:
    """Return JSON-ready HDA, frozen DC totals, HTFT, coverage, and formal readiness.

    HDA compares all five Elo forecasts and the numeric DC reference on the same fixtures.
    Frozen DC intervals are scored only where that cohort also has a valid interval vector.
    HTFT has its own cohort; the target and historical coverage flags are tracked separately.
    Paired deltas are candidate minus reference, with sample SE across the same fixtures.
    Formal qualification describes the window and sample only; neither it nor the per-model
    statistical checks authorize promotion. Inputs join only by canonical key; duplicate
    keys are errors, never extra observations or last-write-wins joins.
    """
    if rules is None:
        rules, _, _ = load_config()
    zone = ZoneInfo(rules["timezone"])
    bucket_counts = [round(1 / width) for width in rules["bin_widths"]]
    predicted = _index(predictions, "prediction")
    settled = _index(settlements, "settlement")
    hda_rows: list[dict] = []
    htft_rows: list[dict] = []
    interval_rows: list[tuple[str, _Scored]] = []
    coverage_rows: list[dict] = []
    hda_exclusions: Counter[str] = Counter()
    all_modes = {row["mode"] for row in predictions}
    mode = next(iter(all_modes)) if len(all_modes) == 1 else "mixed" if all_modes else None

    for key, prediction in sorted(predicted.items()):
        fixture = prediction["fixture"]
        match_date = _fixture_day(fixture, zone)
        iso = match_date.isocalendar()
        dimensions = {
            name: match_date.isoformat()[:7] if name == "month" else str(fixture[name])
            for name in COVERAGE_DIMENSIONS
        }
        settlement = settled.get(key)
        ft, ft_reason, probs, hda_failure = _hda_input(prediction, settlement)
        ht, target_reason = _target_ht(settlement, ft)

        if hda_failure:
            hda_exclusions[hda_failure] += 1
        else:
            actual_ft = _result(ft)
            hda_rows.append({
                "key": key,
                **dimensions,
                "iso_week": f"{iso.year:04d}-W{iso.week:02d}",
                "scores": {
                    model: _score(vector, actual_ft)
                    for model, vector in probs.items()
                },
            })
            if (intervals := _vector(prediction.get("total_intervals"), INTERVALS)) is not None:
                total = sum(ft)
                interval_rows.append((key, _score(intervals, 0 if total < 2 else 1 if total < 4 else 2)))

        history = prediction["coverage"]
        historical_available = history["historical_ht_available"] is True
        history_reason = history.get("coverage_failure_reason")
        history_ready = historical_available and history_reason is None
        htft_probs = _vectors(prediction.get("htft"), HTFT_MODELS, HTFT)
        # Primary failure reasons are exclusive. Independent reasons remain available for diagnosis.
        if ht is None:
            status, reason = "target_ht_unavailable", target_reason
        elif not history_ready:
            status, reason = "historical_ht_unavailable", history_reason or "missing_historical_ht"
        elif ft is None:
            status, reason = "target_ft_unavailable", ft_reason
        elif len(htft_probs) != len(HTFT_MODELS):
            status, reason = "htft_probabilities_unavailable", (
                prediction.get("prediction_failure_reason")
                or next(iter(prediction.get("htft_experiment_failures", {}).values()), None)
                or "missing_or_invalid_htft_probabilities"
            )
        else:
            status, reason = "covered", None
            actual_htft = _result(ht) * len(HDA) + _result(ft)
            htft_rows.append({
                "key": key,
                "scores": {model: _score(vector, actual_htft) for model, vector in htft_probs.items()},
            })
        coverage_rows.append({
            "key": key,
            **dimensions,
            "source_match_id": fixture["source_match_id"],
            "target_ht_available": ht is not None,
            "target_ht_failure_reason": target_reason,
            "historical_ht_available": historical_available,
            "historical_ht_ready": history_ready,
            "historical_ht_raw_count": history.get("historical_ht_raw_count"),
            "historical_ht_weight_sum": history.get("historical_ht_weight_sum"),
            "historical_ht_kish_count": history.get("historical_ht_kish_count"),
            "historical_ht_coverage_status": history.get("coverage_status"),
            "historical_ht_failure_reason": history_reason,
            "coverage_status": status,
            "coverage_failure_reason": reason,
            "status": status,
            "failure_reason": reason,
        })

    n = len(hda_rows)
    intervals = _interval_report(interval_rows, n)
    by_league = _group(hda_rows, "country", "league_id")
    by_month = _group(hda_rows, "month")
    by_week = _group(hda_rows, "iso_week")
    league_metrics: dict[str, dict] = {}
    for (country, league_id), rows in by_league.items():
        league_metrics.setdefault(country, {})[league_id] = _hda_block(rows, bucket_counts)
    baseline = [row["scores"][ELO_MODELS[0]] for row in hda_rows]
    hda_paired = {
        model: _loss_comparison([row["scores"][model] for row in hda_rows], baseline)
        for model in (*ELO_MODELS[1:], DC_REFERENCE)
    }
    minimum = thresholds(rules)
    observed = {"matches": n, "leagues": len(by_league), "months": len(by_month)}
    sample_minimum_met = all(observed[name] >= required for name, required in minimum.items())
    promotion_constraints = {}
    for model in ELO_MODELS[1:]:
        ll = hda_paired[model]["log_loss"]
        promotion_constraints[model] = {
            # A zero delta with zero SE is not an improvement.
            "logloss_improves_by_2se": ll["delta"] < 0 and ll["delta"] <= (
                -ll["se"] * rules["logloss_improvement_paired_se_multiple"]
            )
            if ll["two_se"] is not None else None,
            "candidate_goal_interval_hits_non_regression": None,
            "candidate_goal_interval_reason": "ELO_HAS_NO_GOAL_INTERVAL_FORECAST",
            "passed": False,
        }
    return {
        "mode": mode,
        "hda": {
            "keys": [row["key"] for row in hda_rows],
            "exclusion_counts": dict(hda_exclusions),
            "overall": _hda_block(hda_rows, bucket_counts),
            "by_league": league_metrics,
            "by_month": {label: _hda_block(rows, bucket_counts) for (label,), rows in by_month.items()},
            "by_iso_week": {label: _hda_block(rows, bucket_counts) for (label,), rows in by_week.items()},
            "calibration_min_bin_sample": MIN_BIN_SAMPLE,
            "paired_reference": ELO_MODELS[0],
            "paired": hda_paired,
            "two_se_gate": {
                model: _gate(list(hda_paired[model].values())) for model in ELO_MODELS[1:]
            },
        },
        "interval_non_regression": intervals,
        "htft": _htft_report(htft_rows),
        "coverage": {
            "overall": _coverage_counts(coverage_rows),
            "grouped": {
                dimension: {
                    value: _coverage_counts(rows)
                    for (value,), rows in _group(coverage_rows, dimension).items()
                }
                for dimension in COVERAGE_DIMENSIONS
            },
            "by_combination": [
                dict(zip(COVERAGE_DIMENSIONS, labels, strict=True)) | _coverage_counts(rows)
                for labels, rows in _group(coverage_rows, *COVERAGE_DIMENSIONS).items()
            ],
            "fixtures": coverage_rows,
        },
        "formal_readiness": {
            "window_complete": formal_window_complete,
            "minimum": minimum,
            "observed": observed,
            "sample_minimum_met": sample_minimum_met,
            "qualifies": mode == "formal" and formal_window_complete and sample_minimum_met,
            "two_se_gate": {
                model: _gate([*hda_paired[model].values(), *intervals["shared_dc_paired"].values()])
                for model in ELO_MODELS[1:]
            },
            "promotion_constraints": promotion_constraints,
            "promotion_authorized": False,
        },
    }
