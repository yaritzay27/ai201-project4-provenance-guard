"""Tests for the pure-Python stylometric signal."""

import unittest

from calibration_cases import TEXT_CALIBRATION_CASES
from stylometry import analyze_stylometry


class StylometryTests(unittest.TestCase):
    def test_returns_score_and_supporting_metrics(self):
        result = analyze_stylometry(TEXT_CALIBRATION_CASES["clearly_ai"])

        self.assertGreaterEqual(result["ai_likelihood"], 0.0)
        self.assertLessEqual(result["ai_likelihood"], 1.0)
        self.assertIn("sentence_cv", result["metrics"])
        self.assertIn("mattr", result["metrics"])
        self.assertIn("punctuation_regularity", result["subscores"])

    def test_short_text_is_pulled_toward_neutral(self):
        result = analyze_stylometry("Tiny sentence.")

        self.assertLess(result["reliability"], 0.25)
        self.assertGreater(result["ai_likelihood"], 0.4)
        self.assertLess(result["ai_likelihood"], 0.6)

    def test_calibration_separates_clear_ai_and_human_samples(self):
        ai_result = analyze_stylometry(TEXT_CALIBRATION_CASES["clearly_ai"])
        human_result = analyze_stylometry(TEXT_CALIBRATION_CASES["clearly_human"])

        self.assertGreater(
            ai_result["ai_likelihood"] - human_result["ai_likelihood"],
            0.25,
        )

    def test_formal_human_sample_is_not_forced_to_extreme_ai(self):
        result = analyze_stylometry(
            TEXT_CALIBRATION_CASES["formal_human_borderline"]
        )

        self.assertGreater(result["ai_likelihood"], 0.45)
        self.assertLess(result["ai_likelihood"], 0.65)


if __name__ == "__main__":
    unittest.main()
