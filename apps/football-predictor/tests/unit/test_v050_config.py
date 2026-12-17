"""Schema and algebra for the pre-registered experiments."""

from app.domain.probability_api import predict
from app.domain.v050_config import (
    BANNED_SNAPSHOT_KEYS,
    ExperimentSpec,
    kish_effective_n,
    l2_beta,
    pre_registered,
    shrink_rho,
    shrunk_index,
    tau_feasible,
)
def test_snapshot_has_no_odds_staking_labels_or_ensemble() -> None:
    for spec in pre_registered():
        snap = spec.snapshot()
        assert BANNED_SNAPSHOT_KEYS.isdisjoint(snap)
        assert "ensemble" not in snap


def test_kish_records_three_different_sample_sizes() -> None:
    weights = [1.0, 0.5, 0.25]
    assert sum(weights) == 1.75
    assert abs(kish_effective_n(weights) - 7 / 3) < 1e-12
    assert len(weights) == 3
    raw, shrunk = shrunk_index(3.0, 1.75, 1.5, 10.0, 1.75)
    raw_k, shrunk_k = shrunk_index(3.0, 1.75, 1.5, 10.0, 7 / 3)
    assert raw == raw_k
    assert shrunk != shrunk_k


def test_l2_beta_shrinks_toward_zero() -> None:
    free = l2_beta([1.0, 1.0], [1.0, 1.0], [1.0, 1.0], kappa=0.0)
    shrunk = l2_beta([1.0, 1.0], [1.0, 1.0], [1.0, 1.0], kappa=10.0)
    assert free == 1.0
    assert 0.0 < shrunk < free


def test_rho_shrink_and_feasible_cells() -> None:
    assert abs(shrink_rho(-0.12, 30) - (-0.1025)) < 1e-12
    assert tau_feasible(1.4, 1.1, -0.05)
    assert not tau_feasible(1.4, 1.1, 0.9)


def test_default_predict_snapshot_stays_clean() -> None:
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts" / "build_v050_golden.py"
    spec = spec_from_file_location("build_v050_golden", script)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    bundle = predict(*module.build_case())
    flat = " ".join(bundle.as_dict().keys())
    for banned in ("odds", "stake", "staking", "ensemble"):
        assert banned not in bundle.parameter_snapshot
        assert banned not in flat
    assert bundle.elo_1x2 is not None
    assert bundle.elo_home_rating is not None
    assert bundle.model_version == "poisson-dc-0.4.4"
