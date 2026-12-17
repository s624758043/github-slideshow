import json
import math
import unittest

from app.application.rc050_evaluation import evaluate


BASELINE = "production_baseline"
SHADOW = "shadow_elo_k25"
ELO = (BASELINE, SHADOW, "shadow_elo_k30", "shadow_elo_slope060", "shadow_elo_slope050")
HDA = {"H": 0.6, "D": 0.3, "A": 0.1}
HTFT = {ht + ft: 1 / 9 for ht in "HDA" for ft in "HDA"}


def prediction(key, *, day="2025-12-29", country="JP", league="J1", mode="formal"):
    return {
        "key": key,
        "fixture": {
            "country": country,
            "league_id": league,
            "season_id": "2025",
            "match_date": day,
            "source_name": "official",
            "source_match_id": key,
        },
        "elo": {model: HDA.copy() for model in ELO},
        "dc": HDA.copy(),
        "total_intervals": {"0-1": 0.2, "2-3": 0.3, "4+": 0.5},
        "htft": {model: HTFT.copy() for model in (
            "single_alpha", "dual_alpha", "independent_convolution"
        )},
        "coverage": {
            "historical_ht_available": True,
            "historical_ht_raw_count": 40,
            "historical_ht_weight_sum": 28.5,
            "historical_ht_kish_count": 33.2,
            "coverage_failure_reason": None,
            "coverage_status": "HISTORY_READY",
        },
        "mode": mode,
    }


def settlement(key, *, ft=(1, 0), ht=(0, 0), **extra):
    return dict(key=key, ft_home=ft[0], ft_away=ft[1], ht_home=ht[0], ht_away=ht[1], **extra)


class RC050EvaluationTest(unittest.TestCase):
    def test_scoring_pairing_calibration_and_iso_year(self):
        first = prediction("home")
        first["elo"][SHADOW] = {"H": 0.3, "D": 0.6, "A": 0.1}
        second = prediction("away", day="2026-01-03")
        second["elo"][SHADOW] = {"H": 0.5, "D": 0.3, "A": 0.2}
        report = evaluate(
            [first, second],
            [settlement("away", ft=(0, 4)), settlement("home")],
            formal_window_complete=True,
        )
        hda = report["hda"]
        model = hda["overall"]["models"][BASELINE]
        self.assertEqual(hda["keys"], ["away", "home"])
        self.assertEqual(set(hda["overall"]["models"]), {*ELO, "production_dc"})
        self.assertAlmostEqual(model["log_loss"], -(math.log(0.6) + math.log(0.1)) / 2)
        self.assertAlmostEqual(
            sum(row["weighted_contribution"] for row in model["log_loss_by_actual"].values()),
            model["log_loss"],
        )
        self.assertIsNone(model["log_loss_by_actual"]["D"]["class_log_loss"])
        self.assertAlmostEqual(model["brier"], (0.26 + 1.26) / 2)
        self.assertAlmostEqual(model["rps"], (0.17 + 1.17) / 2)
        self.assertEqual(hda["by_iso_week"]["2026-W01"]["n"], 2)
        self.assertEqual(hda["by_league"]["JP"]["J1"]["n"], 2)
        self.assertEqual(hda["by_month"]["2025-12"]["n"], 1)

        for width, p_bin in ((10, 6), (20, 12)):
            calibration = model["calibration"][str(width)]
            self.assertEqual(len(calibration["by_class"]["H"]), width)
            self.assertEqual(calibration["by_class"]["H"][p_bin]["observed_rate"], 0.5)
            top_bin = calibration["top_category"][p_bin]
            self.assertEqual(top_bin["observed_count"], 1)
            self.assertEqual(top_bin["sample_status"], "small")
            self.assertAlmostEqual(top_bin["wilson_95"][0], 0.09453, places=5)
            self.assertAlmostEqual(top_bin["wilson_95"][1], 0.90547, places=5)
            self.assertIsNone(calibration["top_category"][0]["wilson_95"])

        pair = hda["paired"][SHADOW]["log_loss"]
        self.assertAlmostEqual(pair["delta"], 0)
        self.assertAlmostEqual(pair["se"], math.log(2))
        self.assertAlmostEqual(pair["two_se"], 2 * math.log(2))
        self.assertTrue(pair["within_2se"])
        intervals = report["interval_non_regression"]
        self.assertFalse(intervals["elo_emits_intervals"])
        self.assertEqual(intervals["keys"], hda["keys"])
        self.assertAlmostEqual(intervals["metrics"]["log_loss"], -math.log(0.2 * 0.5) / 2)
        self.assertEqual(intervals["shared_dc_paired"]["log_loss"]["delta"], 0)
        self.assertTrue(intervals["two_se_gate"]["passed"])
        json.dumps(report, allow_nan=False)

    def test_independent_htft_and_exclusive_coverage(self):
        no_elo = prediction("no-elo")
        no_elo["elo"] = None
        no_elo["htft"]["dual_alpha"] = dict.fromkeys(HTFT, 0) | {"DA": 1}
        no_dc = prediction("no-dc")
        no_dc["dc"] = None
        both_missing = prediction("both-missing")
        both_missing["coverage"].update(
            historical_ht_available=False, coverage_failure_reason="HISTORICAL_HT_INSUFFICIENT"
        )
        history_missing = prediction("history-missing")
        history_missing["coverage"]["coverage_failure_reason"] = "HISTORICAL_HT_ZERO_TOTAL"
        partial_probs = prediction("partial-probs")
        partial_probs["htft"]["independent_convolution"] = None
        invalid_ht = prediction("invalid-ht")
        report = evaluate(
            [no_elo, no_dc, both_missing, history_missing, partial_probs, invalid_ht],
            [
                settlement("no-elo", ft=(0, 1)),
                settlement("no-dc"),
                settlement("both-missing", ht_failure_reason="SOURCE_MATCH_CONFLICT"),
                settlement("history-missing"),
                settlement("partial-probs"),
                settlement("invalid-ht", ht=(0, 1)),
            ],
            formal_window_complete=True,
        )
        self.assertEqual(report["hda"]["keys"], [
            "both-missing", "history-missing", "invalid-ht", "partial-probs",
        ])
        self.assertEqual(report["htft"]["keys"], ["no-dc", "no-elo"])
        dual = report["htft"]["models"]["dual_alpha"]
        self.assertEqual(dual["hits"], 1)
        self.assertAlmostEqual(dual["nll"], math.log(9) / 2)
        pair = report["htft"]["paired"][0]
        self.assertAlmostEqual(pair["nll"]["delta"], -math.log(9) / 2)
        self.assertAlmostEqual(pair["nll"]["se"], math.log(9) / 2)
        self.assertEqual(pair["hit_rate"]["delta"], 0.5)

        coverage = report["coverage"]
        overall = coverage["overall"]
        self.assertEqual(overall["status_counts"], {
            "covered": 2, "target_ht_unavailable": 2, "historical_ht_unavailable": 1,
            "htft_probabilities_unavailable": 1,
        })
        self.assertEqual(overall["target_ht_available"], 4)
        self.assertEqual(overall["historical_ht_available"], 5)
        self.assertEqual(overall["historical_ht_ready"], 4)
        self.assertEqual(overall["failure_reason_counts"]["SOURCE_MATCH_CONFLICT"], 1)
        self.assertNotIn("HISTORICAL_HT_INSUFFICIENT", overall["failure_reason_counts"])
        self.assertEqual(overall["history_failure_reason_counts"]["HISTORICAL_HT_INSUFFICIENT"], 1)
        self.assertEqual(coverage["grouped"]["source_name"]["official"], overall)
        self.assertEqual(coverage["by_combination"][0]["season_id"], "2025")
        self.assertEqual(coverage["by_combination"][0]["n"], 6)

    def test_incomplete_pairs_and_report_without_predictions(self):
        first = prediction("first")
        first["total_intervals"] = None
        bad = prediction("bad")
        bad["elo"][SHADOW] = {"H": math.nan, "D": 0.2, "A": 0.3}
        report = evaluate(
            [first, bad, prediction("missing")],
            [settlement("first"), settlement("bad"), settlement("unmatched")],
            formal_window_complete=True,
        )
        self.assertEqual(report["hda"]["keys"], ["first"])
        self.assertIsNone(report["hda"]["paired"][SHADOW]["log_loss"]["within_2se"])
        self.assertEqual(report["hda"]["exclusion_counts"], {
            "missing_or_invalid_elo_probabilities": 1, "missing_settlement": 1,
        })
        self.assertEqual(report["interval_non_regression"]["hda_matches_without_valid_intervals"], 1)
        self.assertEqual(
            report["formal_readiness"]["two_se_gate"][SHADOW], {"complete": False, "passed": None}
        )
        empty = evaluate([], [], formal_window_complete=True)
        self.assertEqual(empty["hda"]["overall"]["n"], 0)
        self.assertIsNone(empty["hda"]["overall"]["models"][BASELINE]["log_loss"])
        self.assertFalse(empty["formal_readiness"]["qualifies"])

    def test_testable_deterioration_and_untestable_interval_are_distinct(self):
        first, second = prediction("first"), prediction("second")
        for row in (first, second):
            row["elo"][SHADOW] = {"H": 0, "D": 1, "A": 0}
        settlements = [settlement("first"), settlement("second")]
        report = evaluate([first, second], settlements, formal_window_complete=True)
        pair = report["hda"]["paired"][SHADOW]["log_loss"]
        self.assertEqual(pair["two_se"], 0)
        self.assertFalse(pair["within_2se"])
        self.assertEqual(
            report["formal_readiness"]["two_se_gate"][SHADOW], {"complete": True, "passed": False}
        )
        self.assertEqual(
            report["hda"]["overall"]["models"][SHADOW]["calibration"]["20"]["top_category"][-1]["n"],
            2,
        )

        second["total_intervals"] = None
        partial = evaluate([first, second], settlements, formal_window_complete=True)
        self.assertEqual(partial["interval_non_regression"]["keys"], ["first"])
        self.assertIsNone(partial["interval_non_regression"]["two_se_gate"]["passed"])
        self.assertFalse(partial["formal_readiness"]["two_se_gate"][SHADOW]["complete"])

    def test_formal_minimum_only_counts_identical_cohort(self):
        predictions = [
            prediction(
                f"match-{i:03d}", day="2025-12-29" if i % 2 else "2026-01-03",
                country="JP" if i % 8 < 4 else "CN", league=f"L{i % 4}",
            )
            for i in range(500)
        ]
        settlements = [settlement(p["key"]) for p in predictions]
        formal = evaluate(predictions, settlements, formal_window_complete=True)["formal_readiness"]
        self.assertEqual(formal["observed"], {"matches": 500, "leagues": 8, "months": 2})
        self.assertTrue(formal["qualifies"])
        self.assertFalse(formal["promotion_authorized"])
        self.assertTrue(formal["two_se_gate"][SHADOW]["complete"])

        for p in predictions:
            p["mode"] = "synthetic"
        synthetic = evaluate(predictions, settlements, formal_window_complete=True)["formal_readiness"]
        self.assertTrue(synthetic["sample_minimum_met"])
        self.assertFalse(synthetic["qualifies"])

        for p in predictions:
            p["mode"] = "formal"
        self.assertFalse(
            evaluate(predictions, settlements, formal_window_complete=False)["formal_readiness"]["qualifies"]
        )
        predictions[-1]["dc"] = None
        too_small = evaluate(predictions, settlements, formal_window_complete=True)["formal_readiness"]
        self.assertEqual(too_small["observed"]["matches"], 499)
        self.assertFalse(too_small["qualifies"])

    def test_duplicate_keys_cannot_inflate_sample(self):
        with self.assertRaisesRegex(ValueError, "duplicate prediction key"):
            evaluate([prediction("x"), prediction("x")], [], formal_window_complete=True)
        with self.assertRaisesRegex(ValueError, "duplicate settlement key"):
            evaluate([], [settlement("x"), settlement("x")], formal_window_complete=True)
