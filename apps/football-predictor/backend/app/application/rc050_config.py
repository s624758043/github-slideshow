"""Versioned configuration is the runtime input, not a copy of hidden defaults."""

import json
import math
from dataclasses import dataclass
from pathlib import Path

from app.application.rc050_inputs import digest

CONFIG_ROOT = Path(__file__).resolve().parents[3] / "configs"
PROTOCOL_PATH = "protocols/v050-rc.v2.json"
ARMS = {
    "production_baseline": None,
    "shadow_elo_k25": "k",
    "shadow_elo_k30": "k",
    "shadow_elo_slope060": "draw_slope",
    "shadow_elo_slope050": "draw_slope",
}


@dataclass(frozen=True)
class EloConfig:
    k: int
    home_points: int
    gamma: float
    draw_slope: float


def _unique_pairs(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("DUPLICATE_RC_CONFIG_FIELD")
    return values


def load_config(root=CONFIG_ROOT):
    files = {}

    def load(relative):
        raw = (root / relative).read_bytes()
        text = raw.decode("utf-8")
        files[relative] = {"sha256": digest(raw), "contents": text}
        return json.loads(text, object_pairs_hook=_unique_pairs)

    baseline = None
    arms = []
    for arm, authorized in ARMS.items():
        spec = load(f"models/{arm}.v1.json")
        if set(spec) != {"schema", "id", "elo"} or spec["schema"] != "rc050-elo-v1" or spec["id"] != arm:
            raise ValueError(f"INVALID_RC_MODEL_CONFIG: {arm}")
        values = spec["elo"]
        if set(values) != {"k", "home_points", "gamma", "draw_slope"}:
            raise ValueError(f"INVALID_RC_ELO_FIELDS: {arm}")
        k, points, gamma, slope = (values[key] for key in ("k", "home_points", "gamma", "draw_slope"))
        if (type(k) is not int or k <= 0 or type(points) is not int
                or type(gamma) not in (int, float) or gamma != 1.0
                or type(slope) not in (int, float) or not math.isfinite(slope) or slope <= 0):
            raise ValueError(f"INVALID_RC_ELO_VALUE: {arm}")
        if authorized is None:
            baseline = values
        elif {key for key, value in values.items() if value != baseline[key]} != {authorized}:
            raise ValueError(f"UNAUTHORIZED_RC_ELO_CHANGE: {arm}")
        arms.append((arm, EloConfig(**values)))

    rules = load(PROTOCOL_PATH)
    required = {
        "schema": "rc050-protocol-v2", "model_set": "rc050-elo-v1", "timezone": "Asia/Shanghai",
        "start_policy": "next_full_local_day_after_registration",
        "seal_policy": "first_committed_qualifying_settlement_batch",
        "cohort_policy": "all_frozen_attempts_and_latest_unambiguous_actuals_at_seal",
        "goal_interval_hits_may_drop": False, "hda_order": ["H", "D", "A"],
        "bin_widths": [0.10, 0.05], "promotion": False,
    }
    integers = {"same_match_min": 500, "league_min": 8, "month_min": 2,
                "issue_horizon_hours": 1, "logloss_improvement_paired_se_multiple": 2}
    if (set(rules) != set(required) | set(integers)
            or any(rules[k] != v for k, v in required.items())
            or rules["promotion"] is not False or rules["goal_interval_hits_may_drop"] is not False
            or any(type(rules[k]) is not int or rules[k] < v for k, v in integers.items())):
        raise ValueError("INVALID_RC_PROTOCOL_CONFIG")
    return rules, tuple(arms), files
