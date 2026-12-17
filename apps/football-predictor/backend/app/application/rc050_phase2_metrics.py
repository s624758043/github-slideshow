"""Coverage and post-seal scoring for the four RC 0.5.0 Phase 2 lines.

The runner owns evidence admission, mode, and sealing. These functions neither
infer mode nor read or write the ledger.
"""

from collections import Counter
from collections.abc import Mapping
from math import fsum, isclose, log
from numbers import Real
from zoneinfo import ZoneInfo

from app.application.rc050_config import ARMS
from app.application.rc050_inputs import IDENTITY, MATCH_CONTEXT, clock, label


LINE_NAMES = ("hda", "htft", "score", "totals")

_HDA = ("H", "D", "A")
_DC = "production_dc"
_ELO = tuple(ARMS)
_HTFT_MODELS = ("single_alpha", "dual_alpha", "independent_convolution")
_SOURCE_FIELDS = ("country", "league_id", "source_name")
_CLASS_ORDER = {
    "hda": _HDA,
    "htft": tuple(half + full for half in _HDA for full in _HDA),
    # Ascending (total goals, home goals), with each team's support 0..20.
    "score": tuple(
        f"{home}-{total - home}"
        for total in range(41)
        for home in range(max(0, total - 20), min(20, total) + 1)
    ),
    "totals": ("0", "1", "2", "3", "4", "5", "6", "7+"),
}
_CLASS_INDEX = {
    line: {value: i for i, value in enumerate(order)} for line, order in _CLASS_ORDER.items()
}
_MODELS = {
    "hda": (*_ELO, _DC),
    "htft": _HTFT_MODELS,
    "score": (_DC,),
    "totals": (_DC,),
}
_BIN_WIDTHS = (("0.10", 10), ("0.05", 20))


def _check_line(line):
    if line not in LINE_NAMES:
        raise ValueError(f"unknown Phase 2 line: {line!r}")


def _vector(raw, class_index):
    if not isinstance(raw, Mapping) or raw.keys() != class_index.keys():
        return None
    values = tuple(raw[outcome] for outcome in class_index)
    if any(not isinstance(p, Real) or isinstance(p, bool) or not 0 <= p <= 1 for p in values):
        return None
    if not isclose(fsum(values), 1.0, rel_tol=0.0, abs_tol=1e-6):
        return None
    return tuple(map(float, values))


def _vectors(line, features):
    if not isinstance(features, Mapping):
        features = {}
    class_index = _CLASS_INDEX[line]
    vectors = {}
    if line in ("hda", "htft"):
        field, models = ("elo", _ELO) if line == "hda" else ("htft", _HTFT_MODELS)
        variants = features.get(field)
        if not isinstance(variants, Mapping):
            return None, f"missing_or_invalid_{field}_probabilities"
        for model in models:
            vector = _vector(variants.get(model), class_index)
            if vector is None:
                return None, f"missing_or_invalid_{field}_probabilities"
            vectors[model] = vector
    if line != "htft":
        field = "dc" if line == "hda" else line
        vector = _vector(features.get(field), class_index)
        if vector is None:
            return None, f"missing_or_invalid_{field}_probabilities"
        vectors[_DC] = vector
    return vectors, None


def _goals(row, period):
    return row.get(f"{period}_home"), row.get(f"{period}_away")


def _valid_goals(goals):
    return all(type(value) is int and value >= 0 for value in goals)


def _eligible(line, key, prediction, actual, zone, *, qualified=None):
    """Validate joined inputs; do not score, bin, or tally outcomes here."""
    fixture = prediction.get("fixture") if isinstance(prediction, Mapping) else None
    if not isinstance(fixture, Mapping):
        return None, "invalid_fixture"
    source = tuple(fixture.get(field) for field in _SOURCE_FIELDS)
    if not all(isinstance(part, str) and part for part in source):
        return None, "invalid_fixture"
    if qualified is not None and source not in qualified:
        return None, "source_not_qualified"
    try:
        month = clock(fixture.get("kickoff_at")).astimezone(zone).date().isoformat()[:7]
    except (ValueError, OverflowError):
        return None, "invalid_fixture"
    if actual is None:
        return None, "missing_actual"
    if not isinstance(actual, Mapping):
        return None, "invalid_actual"
    if (any(record.get("key", key) != key for record in (prediction, fixture, actual))
            or any(actual[field] != fixture[field] for field in (*IDENTITY, *MATCH_CONTEXT)
                   if field in actual and field in fixture)):
        return None, "actual_fixture_identity_conflict"

    ft = _goals(actual, "ft")
    if None in ft:
        return None, "missing_ft_score"
    if not _valid_goals(ft):
        return None, "invalid_ft_score"
    ht = None
    if line == "htft":
        if reason := actual.get("ht_failure_reason"):
            return None, reason if isinstance(reason, str) else "TARGET_HT_INVALID"
        ht = _goals(actual, "ht")
        if None in ht:
            return None, "TARGET_HT_MISSING" if ht == (None, None) else "TARGET_HT_PARTIAL"
        if not _valid_goals(ht) or any(h > f for h, f in zip(ht, ft)):
            return None, "TARGET_HT_INVALID"
    if line == "score" and max(ft) > 20:
        return None, "score_outside_support"
    vectors, reason = _vectors(line, prediction.get("features"))
    if reason is not None:
        return None, reason
    return (source[:2], month, ft, ht, vectors), None


def members(
    line, predictions, actuals, qualified, zone="Asia/Shanghai"
) -> tuple[list[str], dict[str, int], dict[str, int]]:
    """Return sorted keys, match/league/month counts, and primary exclusion counts.

    ``qualified`` is the caller's exact set of (country, league_id, source_name)
    tuples. Each omitted prediction has one reason; unjoined actuals are not
    predictions and do not enter the counts. No scores are computed here.
    """
    _check_line(line)
    local = ZoneInfo(zone)
    if qualified is None:
        raise ValueError("Phase 2 coverage requires a source allowlist")
    keys, leagues, months = [], set(), set()
    exclusions = Counter()
    for key in sorted(predictions):
        entry, reason = _eligible(
            line, key, predictions[key], actuals.get(key), local, qualified=qualified
        )
        if reason is not None:
            exclusions[reason] += 1
        else:
            league, month, *_ = entry
            keys.append(key)
            leagues.add(league)
            months.add(month)
    observed = {"matches": len(keys), "leagues": len(leagues), "months": len(months)}
    return keys, observed, dict(sorted(exclusions.items()))


def _target_index(line, ft, ht):
    if line == "hda":
        target = label(*ft)
    elif line == "htft":
        target = label(*ht) + label(*ft)
    elif line == "score":
        target = f"{ft[0]}-{ft[1]}"
    else:
        total = sum(ft)
        target = str(total) if total < 7 else "7+"
    return _CLASS_INDEX[line][target]


def _rps(probabilities, target):
    cumulative = 0.0
    terms = []
    for cutoff, p in enumerate(probabilities[:-1]):
        cumulative += p
        terms.append((cumulative - (target <= cutoff)) ** 2)
    return fsum(terms)


def _record_bin(bins, count, probability, hit):
    index = min(int(probability * count), count - 1)
    row = bins.setdefault(index, [0, 0.0, 0])
    row[0] += 1
    row[1] += probability
    row[2] += hit


def _render_bins(bins, count):
    return [
        {
            "lower": i / count, "upper": (i + 1) / count, "n": n,
            "mean_probability": total / n, "observed_count": hits,
            "observed_rate": hits / n,
        }
        for i, (n, total, hits) in sorted(bins.items())
    ]


def _model_metrics(model, rows, order):
    n = len(rows)
    if not n:
        return {
            "n": 0, "log_loss": None, "brier": None, "rps": None,
            "calibration": {
                width: {"top_confidence": [], "classwise": {}} for width, _ in _BIN_WIDTHS
            },
        }
    top_bins = {width: {} for width, _ in _BIN_WIDTHS}
    class_bins = {width: [{} for _ in order] for width, _ in _BIN_WIDTHS}
    log_losses, briers, ranked = [], [], []
    for vectors, target in rows:
        probabilities = vectors[model]
        log_losses.append(-log(max(probabilities[target], 1e-15)))
        briers.append(fsum((p - (i == target)) ** 2 for i, p in enumerate(probabilities)))
        ranked.append(_rps(probabilities, target))
        # Ties use the first class in the published order.
        top = max(range(len(order)), key=probabilities.__getitem__)
        for width, count in _BIN_WIDTHS:
            _record_bin(top_bins[width], count, probabilities[top], top == target)
            for i, (bucket, p) in enumerate(zip(class_bins[width], probabilities)):
                _record_bin(bucket, count, p, i == target)
    return {
        "n": n, "log_loss": fsum(log_losses) / n, "brier": fsum(briers) / n, "rps": fsum(ranked) / n,
        "calibration": {
            width: {
                "top_confidence": _render_bins(top_bins[width], count),
                "classwise": {
                    outcome: _render_bins(buckets, count)
                    for outcome, buckets in zip(order, class_bins[width]) if buckets
                },
            }
            for width, count in _BIN_WIDTHS
        },
    }


def score_line(line, predictions, actuals, keys, zone="Asia/Shanghai") -> dict:
    """Score exactly the sealed keys; raise on duplicate or invalid sealed input.

    Losses are fixture means. Brier is the multiclass sum; RPS is the sum
    over nonterminal CDF cutoffs in ``class_order``, not divided by their
    count. HTFT uses the H/D/A product order by convention. Log loss floors
    the realized probability at 1e-15 (natural log). Calibration emits only
    populated bins, lower-inclusive and upper-exclusive except at 1.0.
    """
    _check_line(line)
    local = ZoneInfo(zone)
    order = _CLASS_ORDER[line]
    sealed = sorted(keys)
    if len(set(sealed)) != len(sealed):
        raise ValueError("duplicate sealed Phase 2 key")

    rows = []
    leagues, months, support = Counter(), Counter(), Counter()
    for key in sealed:
        entry, reason = _eligible(line, key, predictions.get(key), actuals.get(key), local)
        if reason is not None:
            raise ValueError(f"ineligible sealed Phase 2 key {key!r}: {reason}")
        league, month, ft, ht, vectors = entry
        target = _target_index(line, ft, ht)
        leagues[league] += 1
        months[month] += 1
        support[target] += 1
        rows.append((vectors, target))

    league_counts = {}
    for (country, league_id), n in sorted(leagues.items()):
        league_counts.setdefault(country, {})[league_id] = n
    return {
        "line": line,
        "n": len(rows),
        "class_order": list(order),
        "class_support": {outcome: support[i] for i, outcome in enumerate(order)},
        "by_league": league_counts,
        "by_month": dict(sorted(months.items())),
        "models": {model: _model_metrics(model, rows, order) for model in _MODELS[line]},
    }
