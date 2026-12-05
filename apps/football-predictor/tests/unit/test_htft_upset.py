"""HTFT-01..05 and upset definition tests."""

from __future__ import annotations

import app.domain.htft as htft_mod
from app.domain.htft import (
    HTFT_KEYS,
    baseline_independent_product,
    forbidden_default_ht_draw_generator,
    independent_htft,
)
from app.domain.markets import OneXTwo
from app.domain.upset import compute_upset_metrics
import pytest


def test_htft01_nine_probs_sum_to_one() -> None:
    res = independent_htft(1.5, 1.1, rho=-0.05)
    assert set(res.probs) == set(HTFT_KEYS)
    assert abs(res.total() - 1.0) < 1e-9


def test_htft02_ht_draw_not_fixed_third() -> None:
    a = independent_htft(2.2, 0.7)
    b = independent_htft(0.8, 0.8)
    # Different λ → different HT draw rates; neither forced to 1/3
    assert abs(a.ht_draw_rate - 1.0 / 3.0) > 0.01 or abs(b.ht_draw_rate - 1.0 / 3.0) > 0.01
    assert abs(a.ht_draw_rate - b.ht_draw_rate) > 1e-4


def test_htft03_baseline_differs_from_formal() -> None:
    formal = independent_htft(1.6, 1.0)
    baseline = baseline_independent_product(
        {"H": 0.4, "D": 0.3, "A": 0.3},
        {"H": 0.45, "D": 0.28, "A": 0.27},
    )
    assert formal.model_tag.startswith("htft-indep")
    assert baseline.model_tag == "baseline-indep-htft"
    assert formal.probs != baseline.probs


def test_htft04_forbidden_default_ht_draw() -> None:
    assert not hasattr(htft_mod, "default_ht_draw_probs")
    with pytest.raises(RuntimeError):
        forbidden_default_ht_draw_generator()


def test_htft05_reverse_upset_uses_nine() -> None:
    ox = OneXTwo(home=0.55, draw=0.25, away=0.20)
    htft = independent_htft(1.7, 1.0).probs
    metrics = compute_upset_metrics(
        ox,
        htft_probs=htft,
        handicap_probs={"H": 0.4, "D": 0.3, "A": 0.3},
        ht_1x2={"H": 0.4, "D": 0.35, "A": 0.25},
    )
    assert metrics.favorite_side == "home"
    assert abs(metrics.favorite_not_win - (0.25 + 0.20)) < 1e-12
    assert metrics.underdog_win == pytest.approx(0.20)
    assert metrics.htft_reverse is not None
    assert 0.0 <= metrics.htft_reverse <= 1.0
