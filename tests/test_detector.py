"""Tests for the standalone Groq detection signal."""

import unittest
from types import SimpleNamespace

from detector import analyze_text_with_groq, parse_groq_assessment


def fake_response(content):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
            )
        ]
    )


class FakeCompletions:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.call_count = 0

    def create(self, **_kwargs):
        self.call_count += 1
        return fake_response(next(self.responses))


class FakeClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(
            completions=FakeCompletions(responses),
        )


class ParseGroqAssessmentTests(unittest.TestCase):
    def test_parses_valid_json(self):
        result = parse_groq_assessment(
            """
            {
              "ai_likelihood": 0.72,
              "rationale": "The paragraph has highly regular transitions.",
              "indicators": ["regular transitions", "consistent tone"]
            }
            """
        )

        self.assertEqual(result["ai_likelihood"], 0.72)
        self.assertEqual(len(result["indicators"]), 2)

    def test_clamps_score_to_valid_range(self):
        result = parse_groq_assessment(
            """
            {
              "ai_likelihood": 1.4,
              "rationale": "Test rationale.",
              "indicators": []
            }
            """
        )

        self.assertEqual(result["ai_likelihood"], 1.0)

    def test_rejects_invalid_json(self):
        with self.assertRaises(ValueError):
            parse_groq_assessment("not-json")

    def test_retries_once_after_bad_model_format(self):
        client = FakeClient(
            [
                "not-json",
                """
                {
                  "ai_likelihood": 0.31,
                  "rationale": "The writing is irregular and specific.",
                  "indicators": ["personal specificity"]
                }
                """,
            ]
        )

        result = analyze_text_with_groq("A valid test submission.", client=client)

        self.assertEqual(result["ai_likelihood"], 0.31)
        self.assertEqual(client.chat.completions.call_count, 2)


if __name__ == "__main__":
    unittest.main()
