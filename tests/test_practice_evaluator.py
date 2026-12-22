"""
Formal Unit Test Suite for Practice Evaluator Service

Tests app.services.practice_evaluator covering:
1. Accuracy scoring (formula, deadband, cutoff, swara matching, negative deviations, non-finite handling)
2. Stability scoring (formula, plateaus, boundary at 35 cents, cutoff, invalid inputs)
3. Retry factor (scaling, 0.60 floor, non-integers, booleans, edge cases)
4. Telemetry validation (schema, boolean rejection, bounds, swara variants, rejection of arbitrary non-swaras)
5. Individual attempt evaluation (progression gating, quality scores, retry adjustment, labels)
6. Run evaluation (progress weighting, partial runs, quality vs overall distinction, clamping, robust handling)
"""

import math
import unittest

from app.services.practice_evaluator import (
    calculate_accuracy_score,
    calculate_stability_score,
    calculate_retry_factor,
    validate_attempt,
    evaluate_swara_attempt,
    evaluate_run,
    swaras_match,
    get_swara_base_family
)


class TestAccuracyScoring(unittest.TestCase):
    """Test group 1: Pitch accuracy scoring."""

    def test_exact_zero_deviation(self):
        """Correct swara with exactly 0 cents deviation earns 100.0."""
        self.assertEqual(calculate_accuracy_score(0.0, "Sa", "Sa"), 100.0)

    def test_tolerance_deadband_positive(self):
        """Correct swara within +10 cents deadband earns 100.0."""
        self.assertEqual(calculate_accuracy_score(5.0, "Sa", "Sa"), 100.0)
        self.assertEqual(calculate_accuracy_score(10.0, "Sa", "Sa"), 100.0)

    def test_tolerance_deadband_negative(self):
        """Correct swara within -10 cents deadband earns 100.0 (symmetric behavior)."""
        self.assertEqual(calculate_accuracy_score(-5.0, "Sa", "Sa"), 100.0)
        self.assertEqual(calculate_accuracy_score(-10.0, "Sa", "Sa"), 100.0)

    def test_linear_degradation_positive(self):
        """Values between 10 and 50 cents follow the linear formula: (50 - delta) / 40 * 100."""
        # delta = 20 -> (50 - 20) / 40 * 100 = 75.0
        self.assertAlmostEqual(calculate_accuracy_score(20.0, "Sa", "Sa"), 75.0, places=5)
        # delta = 30 -> (50 - 30) / 40 * 100 = 50.0
        self.assertAlmostEqual(calculate_accuracy_score(30.0, "Sa", "Sa"), 50.0, places=5)
        # delta = 40 -> (50 - 40) / 40 * 100 = 25.0
        self.assertAlmostEqual(calculate_accuracy_score(40.0, "Sa", "Sa"), 25.0, places=5)
        # delta = 49.9 -> (50 - 49.9) / 40 * 100 = 0.25
        self.assertAlmostEqual(calculate_accuracy_score(49.9, "Sa", "Sa"), 0.25, places=5)

    def test_linear_degradation_negative(self):
        """Negative deviations follow the symmetric linear formula."""
        self.assertAlmostEqual(calculate_accuracy_score(-20.0, "Sa", "Sa"), 75.0, places=5)
        self.assertAlmostEqual(calculate_accuracy_score(-30.0, "Sa", "Sa"), 50.0, places=5)
        self.assertAlmostEqual(calculate_accuracy_score(-40.0, "Sa", "Sa"), 25.0, places=5)
        self.assertAlmostEqual(calculate_accuracy_score(-49.9, "Sa", "Sa"), 0.25, places=5)

    def test_cutoff_at_and_beyond_50_cents(self):
        """Deviations at 50 cents and beyond earn 0.0."""
        self.assertEqual(calculate_accuracy_score(50.0, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(-50.0, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(50.1, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(-55.0, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(100.0, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(-600.0, "Sa", "Sa"), 0.0)

    def test_wrong_swara_returns_zero(self):
        """Mismatched swaras return 0.0 even with 0 cents deviation."""
        self.assertEqual(calculate_accuracy_score(0.0, "Ri", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(5.0, "Ga", "Ma"), 0.0)
        self.assertEqual(calculate_accuracy_score(0.0, "Pa", "Da"), 0.0)

    def test_swara_variants_match(self):
        """Supported swara notation variants match and calculate accuracy correctly."""
        self.assertEqual(calculate_accuracy_score(5.0, "S", "Sa"), 100.0)
        self.assertEqual(calculate_accuracy_score(5.0, "Sa+", "S+"), 100.0)
        self.assertEqual(calculate_accuracy_score(5.0, "R1", "Ri"), 100.0)

    def test_non_finite_and_invalid_inputs(self):
        """NaN, infinity, None, booleans, and invalid types return 0.0."""
        self.assertEqual(calculate_accuracy_score(float('nan'), "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(float('inf'), "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(float('-inf'), "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(None, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(True, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(False, "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score("10", "Sa", "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(0.0, None, "Sa"), 0.0)
        self.assertEqual(calculate_accuracy_score(0.0, "Sa", None), 0.0)


class TestStabilityScoring(unittest.TestCase):
    """Test group 2: Pitch stability scoring."""

    def test_perfect_stability_plateau(self):
        """Sigma <= 8.0 cents earns a perfect score of 100.0."""
        self.assertEqual(calculate_stability_score(0.0), 100.0)
        self.assertEqual(calculate_stability_score(4.0), 100.0)
        self.assertEqual(calculate_stability_score(8.0), 100.0)

    def test_intermediate_values_formula(self):
        """Intermediate sigma values follow the linear reduction: 100 - ((sigma - 8) / 27) * 75."""
        # sigma = 15: 100 - (7 / 27) * 75 = 80.5555...
        expected_15 = 100.0 - (7.0 / 27.0) * 75.0
        self.assertAlmostEqual(calculate_stability_score(15.0), expected_15, places=5)

        # sigma = 20: 100 - (12 / 27) * 75 = 66.6666...
        expected_20 = 100.0 - (12.0 / 27.0) * 75.0
        self.assertAlmostEqual(calculate_stability_score(20.0), expected_20, places=5)

        # sigma = 25: 100 - (17 / 27) * 75 = 52.7777...
        expected_25 = 100.0 - (17.0 / 27.0) * 75.0
        self.assertAlmostEqual(calculate_stability_score(25.0), expected_25, places=5)

        # sigma = 30: 100 - (22 / 27) * 75 = 38.8888...
        expected_30 = 100.0 - (22.0 / 27.0) * 75.0
        self.assertAlmostEqual(calculate_stability_score(30.0), expected_30, places=5)

    def test_boundary_at_35_cents(self):
        """Sigma = 35.0 boundary gives exactly 25.0."""
        self.assertAlmostEqual(calculate_stability_score(35.0), 25.0, places=5)

    def test_cutoff_beyond_35_cents(self):
        """Sigma > 35.0 cents gives 0.0."""
        self.assertEqual(calculate_stability_score(35.01), 0.0)
        self.assertEqual(calculate_stability_score(36.0), 0.0)
        self.assertEqual(calculate_stability_score(40.0), 0.0)
        self.assertEqual(calculate_stability_score(100.0), 0.0)

    def test_invalid_negative_and_non_finite_inputs(self):
        """Negative values, NaN, infinity, None, booleans, and non-numeric types return 0.0."""
        self.assertEqual(calculate_stability_score(-1.0), 0.0)
        self.assertEqual(calculate_stability_score(-10.0), 0.0)
        self.assertEqual(calculate_stability_score(float('nan')), 0.0)
        self.assertEqual(calculate_stability_score(float('inf')), 0.0)
        self.assertEqual(calculate_stability_score(float('-inf')), 0.0)
        self.assertEqual(calculate_stability_score(None), 0.0)
        self.assertEqual(calculate_stability_score(True), 0.0)
        self.assertEqual(calculate_stability_score(False), 0.0)
        self.assertEqual(calculate_stability_score("8.0"), 0.0)


class TestRetryFactor(unittest.TestCase):
    """Test group 3: Retry factor multiplier."""

    def test_attempt_1_no_reduction(self):
        """Attempt 1 yields a 1.0 multiplier."""
        self.assertEqual(calculate_retry_factor(1), 1.0)

    def test_attempt_2_to_4_scaling(self):
        """Attempts 2 to 4 decrease by 10% per retry."""
        self.assertAlmostEqual(calculate_retry_factor(2), 0.90, places=5)
        self.assertAlmostEqual(calculate_retry_factor(3), 0.80, places=5)
        self.assertAlmostEqual(calculate_retry_factor(4), 0.70, places=5)

    def test_floor_at_attempt_5_and_higher(self):
        """Attempt 5 and higher respect the 0.60 floor."""
        self.assertAlmostEqual(calculate_retry_factor(5), 0.60, places=5)
        self.assertAlmostEqual(calculate_retry_factor(6), 0.60, places=5)
        self.assertAlmostEqual(calculate_retry_factor(10), 0.60, places=5)
        self.assertAlmostEqual(calculate_retry_factor(100), 0.60, places=5)

    def test_zero_negative_and_invalid_inputs(self):
        """Zero, negative integers, floats, booleans, and non-ints default safely to 1.0."""
        self.assertEqual(calculate_retry_factor(0), 1.0)
        self.assertEqual(calculate_retry_factor(-1), 1.0)
        self.assertEqual(calculate_retry_factor(-5), 1.0)
        self.assertEqual(calculate_retry_factor(None), 1.0)
        self.assertEqual(calculate_retry_factor(True), 1.0)
        self.assertEqual(calculate_retry_factor(False), 1.0)
        self.assertEqual(calculate_retry_factor(2.5), 1.0)
        self.assertEqual(calculate_retry_factor("2"), 1.0)


class TestTelemetryValidation(unittest.TestCase):
    """Test group 4: Telemetry payload validation."""

    def setUp(self):
        self.valid_payload = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Sa",
            "attempt_number": 1,
            "mean_cents_deviation": 5.0,
            "cents_std_dev": 7.0,
            "duration_ms": 600.0
        }

    def test_valid_telemetry_passes(self):
        """Valid telemetry returns sanitized dictionary with correct types."""
        cleaned = validate_attempt(self.valid_payload, "Sa")
        self.assertEqual(cleaned["swara_index"], 0)
        self.assertEqual(cleaned["expected_swara"], "Sa")
        self.assertEqual(cleaned["detected_swara"], "Sa")
        self.assertEqual(cleaned["attempt_number"], 1)
        self.assertEqual(cleaned["mean_cents_deviation"], 5.0)
        self.assertEqual(cleaned["cents_std_dev"], 7.0)
        self.assertEqual(cleaned["duration_ms"], 600.0)

    def test_missing_required_fields(self):
        """Missing required fields raise ValueError."""
        for field in ["mean_cents_deviation", "cents_std_dev", "duration_ms", "expected_swara"]:
            with self.subTest(missing_field=field):
                bad = self.valid_payload.copy()
                del bad[field]
                with self.assertRaises(ValueError):
                    validate_attempt(bad, "Sa")

    def test_invalid_data_types(self):
        """Non-dictionary telemetry or string values in numeric fields raise ValueError."""
        with self.assertRaises(ValueError):
            validate_attempt("not-a-dict", "Sa")
        with self.assertRaises(ValueError):
            validate_attempt(None, "Sa")

        for field in ["mean_cents_deviation", "cents_std_dev", "duration_ms"]:
            with self.subTest(invalid_type_field=field):
                bad = self.valid_payload.copy()
                bad[field] = "invalid_string"
                with self.assertRaises(ValueError):
                    validate_attempt(bad, "Sa")

    def test_boolean_rejection_in_numerics(self):
        """Boolean values masquerading as integers/floats are rejected with ValueError."""
        for field in ["mean_cents_deviation", "cents_std_dev", "duration_ms"]:
            with self.subTest(bool_field=field):
                bad_true = self.valid_payload.copy()
                bad_true[field] = True
                with self.assertRaises(ValueError):
                    validate_attempt(bad_true, "Sa")

                bad_false = self.valid_payload.copy()
                bad_false[field] = False
                with self.assertRaises(ValueError):
                    validate_attempt(bad_false, "Sa")

        # Also swara_index and attempt_number reject booleans
        bad_idx = self.valid_payload.copy()
        bad_idx["swara_index"] = True
        with self.assertRaises(ValueError):
            validate_attempt(bad_idx, "Sa")

        bad_att = self.valid_payload.copy()
        bad_att["attempt_number"] = True
        with self.assertRaises(ValueError):
            validate_attempt(bad_att, "Sa")

    def test_nan_and_infinity_rejection(self):
        """NaN, +inf, -inf in any numeric field are rejected."""
        for field in ["mean_cents_deviation", "cents_std_dev", "duration_ms"]:
            for non_finite in [float('nan'), float('inf'), float('-inf')]:
                with self.subTest(field=field, value=non_finite):
                    bad = self.valid_payload.copy()
                    bad[field] = non_finite
                    with self.assertRaises(ValueError):
                        validate_attempt(bad, "Sa")

    def test_measurement_boundaries(self):
        """Out-of-range numeric measurements raise ValueError."""
        # mean_cents_deviation must be within [-1200, 1200]
        bad = self.valid_payload.copy()
        bad["mean_cents_deviation"] = 1200.1
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

        bad["mean_cents_deviation"] = -1200.1
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

        # cents_std_dev must be within [0, 300]
        bad = self.valid_payload.copy()
        bad["cents_std_dev"] = -0.1
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

        bad["cents_std_dev"] = 300.1
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

        # duration_ms must be within [0, 60000]
        bad = self.valid_payload.copy()
        bad["duration_ms"] = -1.0
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

        bad["duration_ms"] = 60000.1
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

        # swara_index must be >= 0
        bad = self.valid_payload.copy()
        bad["swara_index"] = -1
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

        # attempt_number must be >= 1
        bad = self.valid_payload.copy()
        bad["attempt_number"] = 0
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

    def test_invalid_expected_swara(self):
        """Unrecognized expected swaras or mismatches with lesson target raise ValueError."""
        with self.assertRaises(ValueError):
            validate_attempt(self.valid_payload, "")
        with self.assertRaises(ValueError):
            validate_attempt(self.valid_payload, None)
        with self.assertRaises(ValueError):
            validate_attempt(self.valid_payload, "X")
        with self.assertRaises(ValueError):
            validate_attempt(self.valid_payload, "Random")

        # Payload claims "Ri" when lesson expects "Sa"
        bad = self.valid_payload.copy()
        bad["expected_swara"] = "Ri"
        with self.assertRaises(ValueError):
            validate_attempt(bad, "Sa")

    def test_invalid_detected_swaras(self):
        """Unrecognized arbitrary strings in detected_swara are rejected as malformed."""
        for invalid_str in ["X", "Random", "Sfoo", "Rwrong", "Noise123"]:
            with self.subTest(invalid_detected=invalid_str):
                bad = self.valid_payload.copy()
                bad["detected_swara"] = invalid_str
                with self.assertRaises(ValueError):
                    validate_attempt(bad, "Sa")

    def test_legitimate_incorrect_swaras_accepted(self):
        """Legitimate Carnatic swaras that differ from expected note are accepted for evaluation."""
        for legitimate_swara in ["Ri", "Ga", "Ma", "Pa", "Da", "Ni", "R1", "G3", "M2"]:
            with self.subTest(swara=legitimate_swara):
                attempt = self.valid_payload.copy()
                attempt["detected_swara"] = legitimate_swara
                cleaned = validate_attempt(attempt, "Sa")
                self.assertEqual(cleaned["detected_swara"], legitimate_swara)

    def test_swara_notation_variants_and_octaves(self):
        """Supported swara notation variants and octaves are recognized."""
        variants = [
            ("Sa", "Sa"), ("S", "Sa"), ("S+", "Sa"), ("Sa+", "Sa"), ("Ṡ", "Sa"), ("Ṣ", "Sa"),
            ("Ri", "Ri"), ("R", "Ri"), ("R1", "Ri"), ("R2", "Ri"), ("R3", "Ri"), ("Ri1", "Ri"), ("Ree", "Ri"),
            ("Ga", "Ga"), ("G", "Ga"), ("G1", "Ga"), ("G2", "Ga"), ("G3", "Ga"),
            ("Ma", "Ma"), ("M", "Ma"), ("M1", "Ma"), ("M2", "Ma"),
            ("Pa", "Pa"), ("P", "Pa"), ("P+", "Pa"), ("Ṗ", "Pa"), ("P̣", "Pa"),
            ("Da", "Da"), ("D", "Da"), ("D1", "Da"), ("D2", "Da"), ("D3", "Da"), ("Dha", "Da"),
            ("Ni", "Ni"), ("N", "Ni"), ("N1", "Ni"), ("N2", "Ni"), ("N3", "Ni"), ("Nee", "Ni")
        ]
        for token, expected_family in variants:
            with self.subTest(token=token):
                self.assertEqual(get_swara_base_family(token), expected_family)

    def test_arbitrary_strings_do_not_match(self):
        """Arbitrary strings (X, Random, Sfoo, Rwrong) return empty family and fail swaras_match."""
        for invalid in ["X", "Random", "Sfoo", "Rwrong", "SUPER", "RANDOM"]:
            with self.subTest(invalid=invalid):
                self.assertEqual(get_swara_base_family(invalid), "")
                # Cannot match itself or any legitimate swara
                self.assertFalse(swaras_match(invalid, invalid))
                self.assertFalse(swaras_match("Sa", invalid))
                self.assertFalse(swaras_match(invalid, "Sa"))


class TestIndividualAttemptEvaluation(unittest.TestCase):
    """Test group 5: Individual attempt evaluation and lifecycle."""

    def test_flawless_first_attempt(self):
        """Flawless note on first try produces 100.0 final score and in_tune label."""
        payload = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Sa",
            "attempt_number": 1,
            "mean_cents_deviation": 4.0,
            "cents_std_dev": 6.0,
            "duration_ms": 620.0
        }
        res = evaluate_swara_attempt(payload, "Sa", attempt_count=1)
        self.assertTrue(res["is_progression_valid"])
        self.assertEqual(res["accuracy_score"], 100.0)
        self.assertEqual(res["stability_score"], 100.0)
        self.assertEqual(res["composite_score"], 100.0)
        self.assertEqual(res["retry_factor"], 1.0)
        self.assertEqual(res["final_score"], 100.0)
        self.assertEqual(res["feedback_label"], "in_tune")

    def test_retry_adjusted_scores(self):
        """Valid attempt on retries applies retry factor properly."""
        payload = {
            "swara_index": 1,
            "expected_swara": "Ri",
            "detected_swara": "Ri",
            "attempt_number": 3,
            "mean_cents_deviation": 8.0,
            "cents_std_dev": 7.0,
            "duration_ms": 600.0
        }
        res = evaluate_swara_attempt(payload, "Ri", attempt_count=3)
        self.assertTrue(res["is_progression_valid"])
        self.assertEqual(res["composite_score"], 100.0)
        self.assertEqual(res["retry_factor"], 0.80)
        self.assertEqual(res["final_score"], 80.0)

    def test_incorrect_swara_gives_zero_and_wrong_note(self):
        """Incorrect swara produces final_score=0.0, is_progression_valid=False, label=wrong_note."""
        payload = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Ri",
            "attempt_number": 1,
            "mean_cents_deviation": 8.0,
            "cents_std_dev": 7.0,
            "duration_ms": 600.0
        }
        res = evaluate_swara_attempt(payload, "Sa", attempt_count=1)
        self.assertFalse(res["is_progression_valid"])
        self.assertEqual(res["final_score"], 0.0)
        self.assertEqual(res["feedback_label"], "wrong_note")

    def test_inadequate_hold_duration_fails_progression(self):
        """Duration < 550 ms fails progression and receives incomplete_hold label."""
        payload = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Sa",
            "attempt_number": 1,
            "mean_cents_deviation": 5.0,
            "cents_std_dev": 7.0,
            "duration_ms": 549.9
        }
        res = evaluate_swara_attempt(payload, "Sa", attempt_count=1)
        self.assertFalse(res["is_progression_valid"])
        self.assertEqual(res["final_score"], 0.0)
        self.assertEqual(res["feedback_label"], "incomplete_hold")

    def test_pitch_deviation_at_and_beyond_progression_boundary(self):
        """Deviation < 50 passes progression; deviation >= 50 fails progression."""
        # 49.9 cents -> passes progression (accuracy = 0.25)
        payload_pass = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Sa",
            "attempt_number": 1,
            "mean_cents_deviation": 49.9,
            "cents_std_dev": 7.0,
            "duration_ms": 600.0
        }
        res_pass = evaluate_swara_attempt(payload_pass, "Sa", attempt_count=1)
        self.assertTrue(res_pass["is_progression_valid"])
        self.assertGreater(res_pass["final_score"], 0.0)

        # Exactly 50.0 cents -> fails progression
        payload_50 = payload_pass.copy()
        payload_50["mean_cents_deviation"] = 50.0
        res_50 = evaluate_swara_attempt(payload_50, "Sa", attempt_count=1)
        self.assertFalse(res_50["is_progression_valid"])
        self.assertEqual(res_50["final_score"], 0.0)
        self.assertEqual(res_50["accuracy_score"], 0.0)

        # 55.0 cents -> fails progression
        payload_55 = payload_pass.copy()
        payload_55["mean_cents_deviation"] = 55.0
        res_55 = evaluate_swara_attempt(payload_55, "Sa", attempt_count=1)
        self.assertFalse(res_55["is_progression_valid"])
        self.assertEqual(res_55["final_score"], 0.0)

    def test_stability_at_and_beyond_progression_boundary(self):
        """Sigma <= 35.0 passes progression; sigma > 35.0 fails progression."""
        # Sigma = 35.0 -> passes progression
        payload_35 = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Sa",
            "attempt_number": 1,
            "mean_cents_deviation": 5.0,
            "cents_std_dev": 35.0,
            "duration_ms": 600.0
        }
        res_35 = evaluate_swara_attempt(payload_35, "Sa", attempt_count=1)
        self.assertTrue(res_35["is_progression_valid"])
        self.assertEqual(res_35["stability_score"], 25.0)

        # Sigma = 35.1 -> fails progression
        payload_unstable = payload_35.copy()
        payload_unstable["cents_std_dev"] = 35.1
        res_unstable = evaluate_swara_attempt(payload_unstable, "Sa", attempt_count=1)
        self.assertFalse(res_unstable["is_progression_valid"])
        self.assertEqual(res_unstable["stability_score"], 0.0)
        self.assertEqual(res_unstable["final_score"], 0.0)
        self.assertEqual(res_unstable["feedback_label"], "unstable")

    def test_four_progression_conditions_independently(self):
        """Each of the 4 conditions independently causes progression to fail."""
        base = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Sa",
            "attempt_number": 1,
            "mean_cents_deviation": 5.0,
            "cents_std_dev": 7.0,
            "duration_ms": 600.0
        }

        # 1. Swara mismatch fails
        c1 = base.copy()
        c1["detected_swara"] = "Ri"
        self.assertFalse(evaluate_swara_attempt(c1, "Sa")["is_progression_valid"])

        # 2. Short duration fails
        c2 = base.copy()
        c2["duration_ms"] = 540.0
        self.assertFalse(evaluate_swara_attempt(c2, "Sa")["is_progression_valid"])

        # 3. Large deviation fails
        c3 = base.copy()
        c3["mean_cents_deviation"] = 50.0
        self.assertFalse(evaluate_swara_attempt(c3, "Sa")["is_progression_valid"])

        # 4. High instability fails
        c4 = base.copy()
        c4["cents_std_dev"] = 35.1
        self.assertFalse(evaluate_swara_attempt(c4, "Sa")["is_progression_valid"])

    def test_feedback_labels_consistency(self):
        """Feedback labels match implementation criteria."""
        base = {
            "swara_index": 0,
            "expected_swara": "Sa",
            "detected_swara": "Sa",
            "attempt_number": 1,
            "mean_cents_deviation": 5.0,
            "cents_std_dev": 7.0,
            "duration_ms": 600.0
        }
        # In tune: |dev| <= 25 and std <= 20
        self.assertEqual(evaluate_swara_attempt(base, "Sa")["feedback_label"], "in_tune")

        # Sharp: dev > 25
        sharp = base.copy()
        sharp["mean_cents_deviation"] = 30.0
        self.assertEqual(evaluate_swara_attempt(sharp, "Sa")["feedback_label"], "sharp")

        # Flat: dev < -25
        flat = base.copy()
        flat["mean_cents_deviation"] = -30.0
        self.assertEqual(evaluate_swara_attempt(flat, "Sa")["feedback_label"], "flat")

        # Unstable: std > 20 but <= 35
        unstable = base.copy()
        unstable["cents_std_dev"] = 28.0
        self.assertEqual(evaluate_swara_attempt(unstable, "Sa")["feedback_label"], "unstable")


class TestRunEvaluation(unittest.TestCase):
    """Test group 6: Complete sequence run evaluation."""

    def test_flawless_run_produces_100(self):
        """Flawless 8-note run produces 100.0 overall score and 100.0 quality."""
        res = evaluate_run(8, [100.0] * 8)
        self.assertEqual(res["overall_score"], 100.0)
        self.assertEqual(res["completed_quality_average"], 100.0)
        self.assertEqual(res["completed_swaras_count"], 8)
        self.assertTrue(res["is_complete"])

    def test_correct_average_across_multiple_swaras(self):
        """Average across varying scores matches expected mathematical value."""
        # 7 notes at 100.0, 1 note at 80.0 -> total 780 / 8 = 97.5
        scores = [100.0, 100.0, 80.0, 100.0, 100.0, 100.0, 100.0, 100.0]
        res = evaluate_run(8, scores)
        self.assertEqual(res["overall_score"], 97.5)
        self.assertEqual(res["completed_quality_average"], 97.5)
        self.assertTrue(res["is_complete"])

    def test_uncompleted_positions_contribute_zero(self):
        """Uncompleted positions contribute zero to overall score."""
        # 4 notes completed with 100.0 out of 8 expected
        # overall = 400 / 8 = 50.0
        res = evaluate_run(8, [100.0, 100.0, 100.0, 100.0], completed_swaras_count=4)
        self.assertEqual(res["overall_score"], 50.0)
        self.assertFalse(res["is_complete"])

    def test_quality_average_distinct_from_overall_score(self):
        """Completed-note quality average is distinct from progress-weighted overall score."""
        # 2 notes completed with 90.0 out of 10 expected
        # completed_quality_average = 90.0, overall_score = 180 / 10 = 18.0
        res = evaluate_run(10, [90.0, 90.0], completed_swaras_count=2)
        self.assertEqual(res["completed_quality_average"], 90.0)
        self.assertEqual(res["overall_score"], 18.0)
        self.assertFalse(res["is_complete"])

    def test_empty_and_partial_runs(self):
        """Empty runs return 0.0 scores safely."""
        res_empty = evaluate_run(8, [])
        self.assertEqual(res_empty["overall_score"], 0.0)
        self.assertEqual(res_empty["completed_quality_average"], 0.0)
        self.assertEqual(res_empty["completed_swaras_count"], 0)
        self.assertFalse(res_empty["is_complete"])

        res_zero_count = evaluate_run(8, [100.0, 100.0], completed_swaras_count=0)
        self.assertEqual(res_zero_count["overall_score"], 0.0)
        self.assertEqual(res_zero_count["completed_quality_average"], 0.0)
        self.assertEqual(res_zero_count["completed_swaras_count"], 0)

    def test_invalid_total_expected_swaras(self):
        """Zero, negative, non-integer, or boolean total_expected_swaras return safe defaults."""
        for invalid_total in [0, -5, None, "8", True, False]:
            with self.subTest(total=invalid_total):
                res = evaluate_run(invalid_total, [100.0, 100.0])
                self.assertEqual(res["overall_score"], 0.0)
                self.assertEqual(res["completed_quality_average"], 0.0)
                self.assertFalse(res["is_complete"])

    def test_negative_completed_count(self):
        """Negative completed_swaras_count is clamped to 0."""
        res = evaluate_run(8, [100.0, 100.0], completed_swaras_count=-3)
        self.assertEqual(res["overall_score"], 0.0)
        self.assertEqual(res["completed_swaras_count"], 0)

    def test_completed_count_exceeding_expected(self):
        """Completed count exceeding total expected is capped at total expected."""
        # 10 scores provided for N = 8
        scores = [100.0] * 10
        res = evaluate_run(8, scores, completed_swaras_count=10)
        self.assertEqual(res["completed_swaras_count"], 8)
        self.assertEqual(res["overall_score"], 100.0)

    def test_score_list_length_mismatch(self):
        """Fewer scores in list than completed count uses available scores safely."""
        # completed count claims 4, but list only has 2
        res = evaluate_run(8, [100.0, 100.0], completed_swaras_count=4)
        # Sum of available is 200 / 8 = 25.0
        self.assertEqual(res["overall_score"], 25.0)

    def test_scores_clamping(self):
        """Scores above 100 clamp to 100; scores below 0 clamp to 0."""
        # [120.0, -20.0, 80.0] -> clamped to [100.0, 0.0, 80.0] -> sum = 180 / 3 = 60.0
        res = evaluate_run(3, [120.0, -20.0, 80.0])
        self.assertEqual(res["overall_score"], 60.0)
        self.assertEqual(res["completed_quality_average"], 60.0)

    def test_nan_infinity_and_booleans_in_scores(self):
        """NaN, infinity, None, booleans, and invalid items convert to 0.0."""
        # [100.0, float('nan'), float('inf'), True, False, None, 100.0]
        # Valid are items 0 (100) and 6 (100) -> sum = 200 / 7 = 28.57
        scores = [100.0, float('nan'), float('inf'), True, False, None, 100.0]
        res = evaluate_run(7, scores)
        self.assertAlmostEqual(res["overall_score"], round(200.0 / 7.0, 2), places=2)

    def test_evaluator_never_exceeds_100(self):
        """Overall score and quality average never exceed 100.0 or fall below 0.0."""
        res = evaluate_run(5, [999.0] * 5)
        self.assertEqual(res["overall_score"], 100.0)
        self.assertEqual(res["completed_quality_average"], 100.0)

        res_neg = evaluate_run(5, [-999.0] * 5)
        self.assertEqual(res_neg["overall_score"], 0.0)
        self.assertEqual(res_neg["completed_quality_average"], 0.0)


if __name__ == '__main__':
    unittest.main()
