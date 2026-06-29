"""Tests for structured provenance metadata scoring."""

import unittest

from provenance import analyze_provenance


class ProvenanceTests(unittest.TestCase):
    def test_named_generator_is_strong_ai_evidence(self):
        result = analyze_provenance({"generator": "Midjourney v7"})

        self.assertEqual(result["ai_likelihood"], 0.98)
        self.assertEqual(result["evidence_level"], "strong")

    def test_verified_human_credential_is_strong_human_evidence(self):
        result = analyze_provenance(
            {
                "credential": {
                    "claim": "human_created",
                    "verified": True,
                    "issuer": "provenance_guard",
                }
            }
        )

        self.assertEqual(result["ai_likelihood"], 0.02)

    def test_conflicting_metadata_is_neutral(self):
        result = analyze_provenance(
            {
                "generator": "Stable Diffusion",
                "credential": {
                    "claim": "human_created",
                    "verified": True,
                    "issuer": "provenance_guard",
                },
            }
        )

        self.assertEqual(result["ai_likelihood"], 0.5)
        self.assertEqual(result["evidence_level"], "conflicting")

    def test_capture_device_is_only_weak_human_evidence(self):
        result = analyze_provenance({"capture_device": "Example Camera"})

        self.assertEqual(result["ai_likelihood"], 0.40)
        self.assertEqual(result["evidence_level"], "weak")

    def test_missing_metadata_is_neutral(self):
        result = analyze_provenance({})

        self.assertEqual(result["ai_likelihood"], 0.5)
        self.assertEqual(result["evidence_level"], "none")

    def test_untrusted_client_credential_is_not_verified(self):
        result = analyze_provenance(
            {
                "credential": {
                    "claim": "human_created",
                    "verified": True,
                }
            }
        )

        self.assertEqual(result["ai_likelihood"], 0.5)
        self.assertEqual(result["evidence_level"], "none")


if __name__ == "__main__":
    unittest.main()
