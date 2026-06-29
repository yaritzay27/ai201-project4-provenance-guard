"""Character-for-character transparency label tests."""

import unittest

from labels import generate_transparency_label


class TransparencyLabelTests(unittest.TestCase):
    def test_high_confidence_ai_label_matches_spec(self):
        result = generate_transparency_label(0.84)

        self.assertEqual(result["attribution"], "likely_ai")
        self.assertEqual(
            result["label"],
            "AI involvement likely — Automated analysis found strong patterns "
            "associated with AI-generated content (AI-likelihood estimate: "
            "84%). This is an estimate, not proof, and the creator may appeal.",
        )

    def test_high_confidence_human_label_matches_spec(self):
        result = generate_transparency_label(0.12)

        self.assertEqual(result["attribution"], "likely_human")
        self.assertEqual(
            result["label"],
            "Human authorship likely — Automated analysis found strong patterns "
            "associated with human-created content (human-likelihood estimate: "
            "88%). This is an estimate, not proof.",
        )

    def test_uncertain_label_matches_spec(self):
        result = generate_transparency_label(0.60)

        self.assertEqual(result["attribution"], "uncertain")
        self.assertEqual(
            result["label"],
            "Origin uncertain — Automated analysis could not reliably determine "
            "whether this content was created by a human or AI "
            "(AI-likelihood estimate: 60%). Treat this result as inconclusive.",
        )

    def test_boundary_scores_reach_all_variants(self):
        self.assertEqual(
            generate_transparency_label(0.25)["attribution"],
            "likely_human",
        )
        self.assertEqual(
            generate_transparency_label(0.26)["attribution"],
            "uncertain",
        )
        self.assertEqual(
            generate_transparency_label(0.80)["attribution"],
            "likely_ai",
        )


if __name__ == "__main__":
    unittest.main()
