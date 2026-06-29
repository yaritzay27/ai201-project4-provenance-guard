"""Tests for confidence scoring and threshold boundaries."""

import unittest

from scoring import (
    attribution_from_score,
    canonical_score,
    combine_ensemble_scores,
    combine_two_signal_scores,
)


class ScoringTests(unittest.TestCase):
    def test_two_signal_formula_matches_spec(self):
        result = combine_two_signal_scores(0.90, 0.60)

        self.assertAlmostEqual(result["raw_confidence"], 0.78)
        self.assertEqual(result["confidence"], 0.78)
        self.assertEqual(result["attribution"], "uncertain")

    def test_canonical_rounding_is_half_up(self):
        self.assertEqual(canonical_score(0.255), 0.26)
        self.assertEqual(canonical_score(0.795), 0.80)

    def test_threshold_boundaries_match_planning(self):
        cases = {
            0.25: "likely_human",
            0.2500001: "likely_human",
            0.255: "uncertain",
            0.26: "uncertain",
            0.79: "uncertain",
            0.795: "likely_ai",
            0.80: "likely_ai",
        }

        for raw_score, expected in cases.items():
            with self.subTest(raw_score=raw_score):
                self.assertEqual(
                    attribution_from_score(raw_score),
                    expected,
                )

    def test_out_of_range_signal_scores_are_clamped(self):
        result = combine_two_signal_scores(1.4, -0.5)

        self.assertEqual(result["confidence"], 0.60)

    def test_text_ensemble_uses_documented_weights(self):
        result = combine_ensemble_scores(
            0.90,
            0.60,
            0.50,
            content_type="text",
        )

        self.assertEqual(result["confidence"], 0.74)
        self.assertEqual(
            result["weights"],
            {"llm": 0.50, "stylometric": 0.35, "provenance": 0.15},
        )

    def test_image_generator_metadata_can_reach_likely_ai(self):
        result = combine_ensemble_scores(
            0.50,
            0.50,
            0.98,
            content_type="image",
        )

        self.assertEqual(result["confidence"], 0.88)
        self.assertEqual(result["attribution"], "likely_ai")

    def test_image_verified_human_metadata_can_reach_likely_human(self):
        result = combine_ensemble_scores(
            0.50,
            0.50,
            0.02,
            content_type="image",
        )

        self.assertEqual(result["confidence"], 0.12)
        self.assertEqual(result["attribution"], "likely_human")

    def test_image_missing_metadata_remains_uncertain(self):
        result = combine_ensemble_scores(
            0.50,
            0.50,
            0.50,
            content_type="image",
        )

        self.assertEqual(result["confidence"], 0.50)
        self.assertEqual(result["attribution"], "uncertain")


if __name__ == "__main__":
    unittest.main()
