"""Deterministic input hashing for prediction reproducibility."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def input_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
