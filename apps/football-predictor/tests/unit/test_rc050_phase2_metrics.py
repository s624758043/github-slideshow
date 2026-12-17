import json
from math import log

import pytest

from app.application import rc050_phase2_metrics as metrics


_ELO = (
    "production_baseline", "shadow_elo_k25", "shadow_elo_k30",
    "shadow_elo_slope060", "shadow_elo_slope050",
)
_HTFT = ("single_alpha", "dual_alpha", "independent_convolution")
_HDA_CLASSES = ("H", "D", "A")
_HTFT_CLASSES = ("HH", "HD", "HA", "DH", "DD", "DA", "AH", "AD", "AA")
_SCORE_CLASSES = tuple(f"{h}-{a}" for h in range(21) for a in range(21))
_TOTALS_CLASSES = ("0", "1", "2", "3", "4", "5", "6", "7+")
_SOURCE = ("JP", "league-a", "certified")


def _point(classes, target):
    return {outcome: float(outcome == target) for outcome in classes}


def _prediction(**fixture_fields):
    return {
        "fixture": {
            "country": _SOURCE[0], "league_id": _SOURCE[1], "source_name": _SOURCE[2],
            "kickoff_at": "2026-01-31T16:00:00+00:00",
            **fixture_fields,
        },
        "features": {
            "elo": {model: _point(_HDA_CLASSES, "H") for model in _ELO},
            "dc": _point(_HDA_CLASSES, "H"),
            "htft": {model: _point(_HTFT_CLASSES, "DH") for model in _HTFT},
            "score": _point(_SCORE_CLASSES, "1-0"),
            "totals": _point(_TOTALS_CLASSES, "1"),
        },
    }


def _actual(ft=(1, 0), ht=(0, 0), **fields):
    return {
        "ft_home": ft[0], "ft_away": ft[1],
        "ht_home": ht[0], "ht_away": ht[1], "ht_failure_reason": None,
        **fields,
    }


def test_membership_is_independent_and_does_not_score(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("coverage called scoring")

    monkeypatch.setattr(metrics, "_model_metrics", fail)
    monkeypatch.setattr(metrics, "_target_index", fail)
    predictions = {
        "x": _prediction(), "m": _prediction(), "s": _prediction(),
        "t": _prediction(), "h": _prediction(), "b": _prediction(),
    }
    predictions["x"]["features"]["elo"].pop(_ELO[-1])
    predictions["b"]["features"]["dc"] = None
    predictions["s"]["features"]["score"].pop("20-20")
    predictions["t"]["features"]["totals"] = None
    predictions["h"]["features"]["htft"].pop(_HTFT[-1])
    actuals = dict.fromkeys(predictions, _actual())
    actuals["m"] = _actual(ht=(None, None), ht_failure_reason="TARGET_HT_MISSING")
    assert metrics.LINE_NAMES == ("hda", "htft", "score", "totals")

    expected = {
        "hda": (["h", "m", "s", "t"], {
            "missing_or_invalid_elo_probabilities": 1, "missing_or_invalid_dc_probabilities": 1,
        }),
        "htft": (["b", "s", "t", "x"], {
            "TARGET_HT_MISSING": 1, "missing_or_invalid_htft_probabilities": 1,
        }),
        "score": (["b", "h", "m", "t", "x"], {"missing_or_invalid_score_probabilities": 1}),
        "totals": (["b", "h", "m", "s", "x"], {"missing_or_invalid_totals_probabilities": 1}),
    }
    for line, (keys, reasons) in expected.items():
        assert metrics.members(line, predictions, actuals, {_SOURCE}) == (
            keys, {"matches": len(keys), "leagues": 1, "months": 1}, reasons,
        )


def test_qualification_checks_exact_tuple_and_identity_and_does_not_infer_mode():
    predictions = {
        "absent": _prediction(),
        "conflict": _prediction(home_team_id="home"),
        "wrong-key": _prediction(),
        "wrong-source": _prediction(source_name="certified-other"),
        "league-b": _prediction(league_id="league-b", kickoff_at="2026-01-31T15:59:59Z"),
        "other-source-same-league": _prediction(source_name="synthetic"),
        "league-a": _prediction(),
    }
    actuals = {key: _actual() for key in predictions if key != "absent"}
    actuals["actual-only"] = _actual()
    actuals["conflict"] = _actual(home_team_id="other")
    actuals["wrong-key"] = _actual(key="some-other-key")
    qualified = {_SOURCE, ("JP", "league-a", "synthetic"), ("JP", "league-b", "certified")}
    expected_keys = ["league-a", "league-b", "other-source-same-league"]
    reasons = {
        "actual_fixture_identity_conflict": 2, "missing_actual": 1, "source_not_qualified": 1,
    }
    assert metrics.members("hda", predictions, actuals, qualified) == (
        expected_keys, {"matches": 3, "leagues": 2, "months": 2}, reasons,
    )
    assert metrics.members("hda", predictions, actuals, qualified, "UTC") == (
        expected_keys, {"matches": 3, "leagues": 2, "months": 1}, reasons,
    )
    assert metrics.members("hda", predictions, actuals, {"certified"}) == (
        [], {"matches": 0, "leagues": 0, "months": 0}, {"source_not_qualified": len(predictions)},
    )
    block = metrics.score_line("hda", predictions, actuals, list(reversed(expected_keys)))
    assert block["by_league"] == {"JP": {"league-a": 2, "league-b": 1}}
    assert block["by_month"] == {"2026-01": 1, "2026-02": 2}


@pytest.mark.parametrize("ht,reason,expected", [
    ((None, 0), None, "TARGET_HT_PARTIAL"),
    ((None, None), None, "TARGET_HT_MISSING"),
    ((1, 1), None, "TARGET_HT_INVALID"),
    ((True, 0), None, "TARGET_HT_INVALID"),
    ((0, -1), None, "TARGET_HT_INVALID"),
    ((0, 0), "TARGET_HT_PARTIAL", "TARGET_HT_PARTIAL"),
])
def test_only_independently_valid_ht_is_eligible_for_htft(ht, reason, expected):
    predictions = {"a": _prediction()}
    actuals = {"a": _actual(ht=ht, ht_failure_reason=reason)}
    assert metrics.members("htft", predictions, actuals, {_SOURCE}) == (
        [], {"matches": 0, "leagues": 0, "months": 0}, {expected: 1},
    )
    for line in ("hda", "score", "totals"):
        assert metrics.members(line, predictions, actuals, {_SOURCE})[0] == ["a"]


@pytest.mark.parametrize("bad_dc", [
    {"H": 0.6, "D": 0.3}, {"H": 0.6, "D": 0.3, "A": 0.1, "extra": 0},
    {"H": 0.6, "D": 0.3, "A": 0.2}, {"H": 0.6, "D": 0.5, "A": -0.1},
    {"H": float("nan"), "D": 0.0, "A": 0.0}, {"H": float("inf"), "D": 0.0, "A": 0.0},
    {"H": True, "D": 0, "A": 0}, {"H": "1.0", "D": 0, "A": 0},
])
def test_probability_validation_is_exact_and_never_renormalizes(bad_dc):
    prediction = _prediction()
    prediction["features"]["dc"] = bad_dc
    predictions, actuals = {"a": prediction}, {"a": _actual()}
    assert metrics.members("hda", predictions, actuals, {_SOURCE})[2] == {
        "missing_or_invalid_dc_probabilities": 1,
    }
    assert metrics.members("score", predictions, actuals, {_SOURCE})[0] == ["a"]


def test_hda_loss_and_calibration_have_fixed_keys_and_closed_last_bin():
    prediction = _prediction()
    prediction["features"]["dc"] = {"A": 0.1, "D": 0.3, "H": 0.6}
    report = metrics.score_line("hda", {"a": prediction}, {"a": _actual(ft=(0, 1))}, ["a"])
    assert set(report) == {
        "line", "n", "class_order", "class_support", "by_league", "by_month", "models",
    }
    assert report["n"] == 1
    assert report["class_order"] == list(_HDA_CLASSES)
    assert report["class_support"] == {"H": 0, "D": 0, "A": 1}
    assert set(report["models"]) == {*_ELO, "production_dc"}
    dc = report["models"]["production_dc"]
    assert set(dc) == {"n", "log_loss", "brier", "rps", "calibration"}
    assert dc["log_loss"] == pytest.approx(-log(0.1))
    assert dc["brier"] == pytest.approx(1.26)
    assert dc["rps"] == pytest.approx(1.17)
    assert set(dc["calibration"]) == {"0.10", "0.05"}
    for width, upper in (("0.10", 0.2), ("0.05", 0.15)):
        bins = dc["calibration"][width]
        assert set(bins) == {"top_confidence", "classwise"}
        assert bins["top_confidence"][0]["observed_count"] == 0
        assert bins["classwise"]["A"] == [{
            "lower": 0.1, "upper": upper, "n": 1, "mean_probability": 0.1,
            "observed_count": 1, "observed_rate": 1.0,
        }]
    elo = report["models"][_ELO[0]]
    assert elo["log_loss"] == pytest.approx(-log(1e-15))
    assert elo["calibration"]["0.05"]["top_confidence"][0]["upper"] == 1
    assert elo["calibration"]["0.05"]["top_confidence"][0]["lower"] == 0.95
    json.dumps(report, allow_nan=False)


def test_htft_scores_the_joint_target_and_calibration_breaks_ties_by_class_order():
    prediction = _prediction()
    prediction["features"]["htft"] = {
        _HTFT[0]: _point(_HTFT_CLASSES, "HH"),
        _HTFT[1]: dict.fromkeys(_HTFT_CLASSES, 1 / 9),
        _HTFT[2]: _point(_HTFT_CLASSES, "AH"),
    }
    actuals = {"a": _actual(ft=(2, 1), ht=(0, 1))}
    report = metrics.score_line("htft", {"a": prediction}, actuals, ["a"])
    assert report["class_order"] == list(_HTFT_CLASSES)
    assert report["class_support"]["AH"] == 1
    assert tuple(report["models"]) == _HTFT
    assert report["models"][_HTFT[0]]["rps"] == 6
    assert report["models"][_HTFT[2]]["log_loss"] == 0
    tied = report["models"][_HTFT[1]]["calibration"]["0.10"]
    assert tied["top_confidence"][0]["observed_count"] == 0
    assert tied["classwise"]["AH"][0]["observed_count"] == 1


def test_score_order_omits_out_of_support_rows_and_calibration_is_sparse():
    predictions = {key: _prediction() for key in ("a", "edge", "outside")}
    predictions["a"]["features"]["score"] = _point(_SCORE_CLASSES, "2-0")
    predictions["edge"]["features"]["score"] = _point(_SCORE_CLASSES, "20-20")
    actuals = {
        "a": _actual(ft=(0, 2)), "edge": _actual(ft=(20, 20)), "outside": _actual(ft=(0, 21)),
    }
    keys, _, exclusions = metrics.members("score", predictions, actuals, {_SOURCE})
    assert keys == ["a", "edge"]
    assert exclusions == {"score_outside_support": 1}
    report = metrics.score_line("score", predictions, actuals, keys)
    assert len(report["class_order"]) == 441
    assert report["class_order"][:6] == ["0-0", "0-1", "1-0", "0-2", "1-1", "2-0"]
    assert report["class_order"][-1] == "20-20"
    assert report["class_support"]["0-2"] == report["class_support"]["20-20"] == 1
    dc = report["models"]["production_dc"]
    assert dc["rps"] == 1  # Two cutoffs between 2-0 and 0-2, averaged over two fixtures.
    for width in ("0.10", "0.05"):
        classwise = dc["calibration"][width]["classwise"]
        assert len(classwise) == 441
        assert len(classwise["2-0"]) == 2
        assert len(classwise["0-2"]) == 1
        assert classwise["0-2"][0]["n"] == 2


def test_totals_maps_all_totals_of_at_least_seven_to_one_class():
    predictions = {key: _prediction() for key in ("six", "seven", "high")}
    for key, target in (("six", "6"), ("seven", "6"), ("high", "7+")):
        predictions[key]["features"]["totals"] = _point(_TOTALS_CLASSES, target)
    actuals = {
        "six": _actual(ft=(0, 6)), "seven": _actual(ft=(4, 3)), "high": _actual(ft=(21, 21)),
    }
    keys, _, exclusions = metrics.members("totals", predictions, actuals, {_SOURCE})
    assert exclusions == {}
    report = metrics.score_line("totals", predictions, actuals, keys)
    assert report["class_order"] == list(_TOTALS_CLASSES)
    assert report["class_support"]["6"] == 1
    assert report["class_support"]["7+"] == 2
    assert report["models"]["production_dc"]["rps"] == pytest.approx(1 / 3)


def test_scoring_fails_closed_for_invalid_keys_and_returns_strict_json_when_empty():
    predictions, actuals = {"a": _prediction()}, {"a": _actual(ft=(None, 1))}
    for line in metrics.LINE_NAMES:
        assert metrics.members(line, predictions, actuals, {_SOURCE})[2] == {"missing_ft_score": 1}
        with pytest.raises(ValueError, match="missing_ft_score"):
            metrics.score_line(line, predictions, actuals, ["a"])
        report = metrics.score_line(line, predictions, actuals, [])
        assert report["n"] == 0
        assert report["by_month"] == report["by_league"] == {}
        assert set(report["class_support"].values()) == {0}
        for model in report["models"].values():
            assert model["log_loss"] is model["brier"] is model["rps"] is None
        json.dumps(report, allow_nan=False)
    with pytest.raises(ValueError, match="duplicate sealed"):
        metrics.score_line("totals", predictions, actuals, ["a", "a"])
    with pytest.raises(ValueError, match="unknown Phase 2 line"):
        metrics.members("invalid", predictions, actuals, {_SOURCE})
