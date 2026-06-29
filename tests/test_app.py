"""Flask route tests that do not call the live Groq API."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app import create_app
from detector import DetectionServiceError


def ai_like_detector(_text):
    return {
        "ai_likelihood": 0.91,
        "rationale": "The prose is highly uniform.",
        "indicators": ["regular sentence structure"],
        "model": "test-model",
    }


def unavailable_detector(_text):
    raise DetectionServiceError("Test outage")


def neutral_detector(_text):
    return {
        "ai_likelihood": 0.5,
        "rationale": "The evidence is mixed.",
        "indicators": [],
        "model": "test-model",
    }


def human_like_detector(_text):
    return {
        "ai_likelihood": 0.1,
        "rationale": "The writing is personal and irregular.",
        "indicators": ["personal specificity"],
        "model": "test-model",
    }


def ai_like_stylometry(_text):
    return {
        "ai_likelihood": 0.91,
        "raw_score": 0.91,
        "reliability": 1.0,
        "metrics": {"word_count": 100},
        "subscores": {"sentence_uniformity": 0.91},
    }


def neutral_stylometry(_text):
    return {
        "ai_likelihood": 0.5,
        "raw_score": 0.5,
        "reliability": 1.0,
        "metrics": {"word_count": 100},
        "subscores": {"sentence_uniformity": 0.5},
    }


def human_like_stylometry(_text):
    return {
        "ai_likelihood": 0.1,
        "raw_score": 0.1,
        "reliability": 1.0,
        "metrics": {"word_count": 100},
        "subscores": {"sentence_uniformity": 0.1},
    }


class AppRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_directory.name) / "test.db"

    def tearDown(self):
        self.temp_directory.cleanup()

    def make_client(
        self,
        detector=ai_like_detector,
        stylometric_detector=ai_like_stylometry,
    ):
        app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(self.db_path),
                "DETECTOR": detector,
                "STYLOMETRIC_DETECTOR": stylometric_detector,
            }
        )
        return app.test_client()

    def issue_credential(self, client, creator_id="verified-creator"):
        with patch(
            "credentials.secrets.choice",
            return_value=("Type the word ORIGIN in lowercase.", "origin"),
        ):
            challenge_response = client.post(
                "/verification/challenge",
                json={"creator_id": creator_id},
            )
        self.assertEqual(challenge_response.status_code, 201)
        challenge = challenge_response.get_json()

        credential_response = client.post(
            "/verification/complete",
            json={
                "creator_id": creator_id,
                "challenge_id": challenge["challenge_id"],
                "challenge_answer": "origin",
                "process_description": (
                    "I drafted the work, revised it, and retained my source files."
                ),
                "human_attestation": True,
            },
        )
        self.assertEqual(credential_response.status_code, 201)
        return credential_response.get_json()

    def test_submit_returns_signal_and_writes_log(self):
        client = self.make_client()

        response = client.post(
            "/submit",
            json={
                "text": "A deliberately polished test paragraph.",
                "creator_id": "test-user",
            },
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["attribution"], "likely_ai")
        self.assertEqual(body["confidence"], 0.85)
        self.assertEqual(body["signals"]["llm_score"], 0.91)
        self.assertEqual(body["signals"]["stylometric_score"], 0.91)
        self.assertEqual(body["signals"]["provenance_score"], 0.5)
        self.assertTrue(body["content_id"])
        self.assertTrue(body["label"].startswith("AI involvement likely"))

        log_response = client.get("/log")
        entries = log_response.get_json()["entries"]

        self.assertEqual(log_response.status_code, 200)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["content_id"], body["content_id"])
        self.assertEqual(entries[0]["signals"]["llm"]["score"], 0.91)
        self.assertEqual(entries[0]["signals"]["stylometric"]["score"], 0.91)
        self.assertEqual(entries[0]["signals"]["provenance"]["score"], 0.5)

    def test_submit_rejects_missing_text(self):
        client = self.make_client()

        response = client.post(
            "/submit",
            json={"creator_id": "test-user"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"]["code"], "invalid_text")

    def test_submit_returns_503_when_detector_is_unavailable(self):
        client = self.make_client(unavailable_detector)

        response = client.post(
            "/submit",
            json={
                "text": "A valid submission.",
                "creator_id": "test-user",
            },
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.get_json()["error"]["code"],
            "detection_service_unavailable",
        )

    def test_image_description_and_generator_metadata_are_supported(self):
        client = self.make_client(
            detector=neutral_detector,
            stylometric_detector=neutral_stylometry,
        )

        response = client.post(
            "/submit",
            json={
                "content_type": "image",
                "description": "A digital painting of a rainy city.",
                "metadata": {"generator": "Midjourney v7"},
                "creator_id": "artist-1",
            },
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["analysis_scope"], "image_description_and_metadata")
        self.assertEqual(body["signals"]["provenance_score"], 0.98)
        self.assertEqual(body["confidence"], 0.88)
        self.assertEqual(body["attribution"], "likely_ai")

    def test_image_missing_description_is_rejected(self):
        client = self.make_client()

        response = client.post(
            "/submit",
            json={
                "content_type": "image",
                "metadata": {},
                "creator_id": "artist-1",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.get_json()["error"]["code"],
            "invalid_description",
        )

    def test_verified_human_credential_is_issued_and_displayed(self):
        client = self.make_client(
            detector=neutral_detector,
            stylometric_detector=neutral_stylometry,
        )
        credential = self.issue_credential(client)

        response = client.post(
            "/submit",
            json={
                "content_type": "image",
                "description": "A hand-painted landscape study.",
                "metadata": {},
                "creator_id": "verified-creator",
                "human_credential_id": credential["credential_id"],
            },
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["signals"]["provenance_score"], 0.02)
        self.assertEqual(body["confidence"], 0.12)
        self.assertEqual(body["attribution"], "likely_human")
        self.assertEqual(
            body["provenance_certificate"]["badge"],
            "Verified Human",
        )
        self.assertIn(
            "creator completed",
            body["provenance_certificate"]["display_text"],
        )

    def test_client_supplied_verified_flag_is_not_trusted(self):
        client = self.make_client(
            detector=neutral_detector,
            stylometric_detector=neutral_stylometry,
        )

        response = client.post(
            "/submit",
            json={
                "content_type": "image",
                "description": "An image with forged credential metadata.",
                "creator_id": "unverified-creator",
                "metadata": {
                    "credential": {
                        "claim": "human_created",
                        "verified": True,
                        "issuer": "provenance_guard",
                    }
                },
            },
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["signals"]["provenance_score"], 0.5)
        self.assertIsNone(body["provenance_certificate"])

    def test_credential_cannot_be_used_by_another_creator(self):
        client = self.make_client(
            detector=neutral_detector,
            stylometric_detector=neutral_stylometry,
        )
        credential = self.issue_credential(client, creator_id="owner")

        response = client.post(
            "/submit",
            json={
                "text": "A submission from the wrong credential owner.",
                "creator_id": "different-creator",
                "human_credential_id": credential["credential_id"],
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.get_json()["error"]["code"],
            "credential_owner_mismatch",
        )

    def test_challenge_rejects_wrong_answer_and_reuse(self):
        client = self.make_client()
        with patch(
            "credentials.secrets.choice",
            return_value=("Type the word ORIGIN in lowercase.", "origin"),
        ):
            challenge = client.post(
                "/verification/challenge",
                json={"creator_id": "challenge-user"},
            ).get_json()

        completion_body = {
            "creator_id": "challenge-user",
            "challenge_id": challenge["challenge_id"],
            "challenge_answer": "wrong",
            "process_description": (
                "I drafted the work, revised it, and kept my original materials."
            ),
            "human_attestation": True,
        }
        wrong = client.post("/verification/complete", json=completion_body)
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(
            wrong.get_json()["error"]["code"],
            "incorrect_challenge_answer",
        )

        completion_body["challenge_answer"] = "origin"
        completed = client.post("/verification/complete", json=completion_body)
        self.assertEqual(completed.status_code, 201)

        reused = client.post("/verification/complete", json=completion_body)
        self.assertEqual(reused.status_code, 409)
        self.assertEqual(
            reused.get_json()["error"]["code"],
            "challenge_already_used",
        )

    def test_challenge_enforces_owner_and_expiration(self):
        client = self.make_client()
        with patch(
            "credentials.secrets.choice",
            return_value=("Type the word ORIGIN in lowercase.", "origin"),
        ):
            challenge = client.post(
                "/verification/challenge",
                json={"creator_id": "challenge-owner"},
            ).get_json()

        completion_body = {
            "creator_id": "different-creator",
            "challenge_id": challenge["challenge_id"],
            "challenge_answer": "origin",
            "process_description": (
                "I drafted the work, revised it, and kept my original materials."
            ),
            "human_attestation": True,
        }
        wrong_owner = client.post(
            "/verification/complete",
            json=completion_body,
        )
        self.assertEqual(wrong_owner.status_code, 403)

        with closing(sqlite3.connect(self.db_path)) as connection:
            with connection:
                connection.execute(
                    """
                    UPDATE verification_challenges
                    SET expires_at = '2000-01-01T00:00:00.000Z'
                    WHERE challenge_id = ?
                    """,
                    (challenge["challenge_id"],),
                )

        completion_body["creator_id"] = "challenge-owner"
        expired = client.post(
            "/verification/complete",
            json=completion_body,
        )
        self.assertEqual(expired.status_code, 400)
        self.assertEqual(
            expired.get_json()["error"]["code"],
            "challenge_expired",
        )

    def test_unknown_and_expired_credentials_are_rejected(self):
        client = self.make_client(
            detector=neutral_detector,
            stylometric_detector=neutral_stylometry,
        )
        submission_body = {
            "text": "A submission using a credential.",
            "creator_id": "credential-owner",
            "human_credential_id": "missing-credential",
        }
        unknown = client.post("/submit", json=submission_body)
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(
            unknown.get_json()["error"]["code"],
            "credential_not_found",
        )

        credential = self.issue_credential(
            client,
            creator_id="credential-owner",
        )
        with closing(sqlite3.connect(self.db_path)) as connection:
            with connection:
                connection.execute(
                    """
                    UPDATE human_credentials
                    SET expires_at = '2000-01-01T00:00:00.000Z'
                    WHERE credential_id = ?
                    """,
                    (credential["credential_id"],),
                )

        submission_body["human_credential_id"] = credential["credential_id"]
        expired = client.post("/submit", json=submission_body)
        self.assertEqual(expired.status_code, 400)
        self.assertEqual(
            expired.get_json()["error"]["code"],
            "credential_not_found",
        )

    def test_submit_can_reach_human_label(self):
        client = self.make_client(
            detector=human_like_detector,
            stylometric_detector=human_like_stylometry,
        )

        response = client.post(
            "/submit",
            json={
                "text": "A personal and irregular test submission.",
                "creator_id": "human-test-user",
            },
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["attribution"], "likely_human")
        self.assertTrue(body["label"].startswith("Human authorship likely"))

    def test_submit_can_reach_uncertain_label(self):
        client = self.make_client(
            detector=neutral_detector,
            stylometric_detector=neutral_stylometry,
        )

        response = client.post(
            "/submit",
            json={
                "text": "A deliberately neutral test submission.",
                "creator_id": "uncertain-test-user",
            },
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["attribution"], "uncertain")
        self.assertTrue(body["label"].startswith("Origin uncertain"))

    def test_appeal_updates_status_and_is_visible_in_log(self):
        client = self.make_client()
        submission = client.post(
            "/submit",
            json={
                "text": "A submission that will be appealed.",
                "creator_id": "test-user",
            },
        ).get_json()

        response = client.post(
            "/appeal",
            json={
                "content_id": submission["content_id"],
                "creator_reasoning": (
                    "I wrote this myself from personal experience."
                ),
            },
        )
        body = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["status"], "under_review")
        self.assertIn("under review", body["review_notice"])

        entries = client.get("/log").get_json()["entries"]
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["event_type"], "appeal")
        self.assertEqual(entries[0]["status"], "under_review")
        self.assertEqual(
            entries[0]["appeal_reasoning"],
            "I wrote this myself from personal experience.",
        )
        self.assertEqual(entries[1]["event_type"], "classification")

        duplicate = client.post(
            "/appeal",
            json={
                "content_id": submission["content_id"],
                "creator_reasoning": "This second appeal should not be accepted.",
            },
        )
        self.assertEqual(duplicate.status_code, 409)

    def test_appeal_unknown_content_id_returns_404(self):
        client = self.make_client()

        response = client.post(
            "/appeal",
            json={
                "content_id": "missing-id",
                "creator_reasoning": "This content does not exist in storage.",
            },
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.get_json()["error"]["code"],
            "content_not_found",
        )

    def test_submit_rate_limit_returns_429_after_ten_requests(self):
        client = self.make_client()

        statuses = [
            client.post(
                "/submit",
                json={
                    "text": f"Rate-limit test submission number {index}.",
                    "creator_id": "rate-limit-user",
                },
            ).status_code
            for index in range(12)
        ]

        self.assertEqual(statuses[:10], [200] * 10)
        self.assertEqual(statuses[10:], [429, 429])

        limited_response = client.post(
            "/submit",
            json={
                "text": "One additional limited request.",
                "creator_id": "rate-limit-user",
            },
        )
        self.assertEqual(
            limited_response.get_json()["error"]["code"],
            "rate_limit_exceeded",
        )

    def test_analytics_and_dashboard_use_saved_records(self):
        client = self.make_client(
            detector=neutral_detector,
            stylometric_detector=neutral_stylometry,
        )
        empty_metrics = client.get("/analytics").get_json()
        self.assertEqual(empty_metrics["total_submissions"], 0)
        self.assertEqual(empty_metrics["appeal_rate"], 0.0)

        ordinary = client.post(
            "/submit",
            json={
                "text": "An ordinary submission with neutral evidence.",
                "creator_id": "ordinary-creator",
            },
        ).get_json()
        credential = self.issue_credential(client)
        client.post(
            "/submit",
            json={
                "content_type": "image",
                "description": "A hand-painted landscape study.",
                "metadata": {},
                "creator_id": "verified-creator",
                "human_credential_id": credential["credential_id"],
            },
        )
        client.post(
            "/appeal",
            json={
                "content_id": ordinary["content_id"],
                "creator_reasoning": (
                    "I created this work and want a human review of the result."
                ),
            },
        )

        metrics = client.get("/analytics").get_json()
        self.assertEqual(metrics["total_submissions"], 2)
        self.assertEqual(metrics["attribution_counts"]["uncertain"], 1)
        self.assertEqual(metrics["attribution_counts"]["likely_human"], 1)
        self.assertEqual(metrics["appealed_submissions"], 1)
        self.assertEqual(metrics["appeal_rate"], 0.5)
        self.assertEqual(metrics["average_confidence"], 0.31)
        self.assertEqual(metrics["verified_human_submissions"], 1)
        self.assertEqual(metrics["verified_human_rate"], 0.5)

        dashboard = client.get("/dashboard")
        dashboard_text = dashboard.get_data(as_text=True)
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("Provenance Guard Analytics", dashboard_text)
        self.assertIn("Detection patterns", dashboard_text)
        self.assertIn("Appeal rate", dashboard_text)
        self.assertIn("Verified Human usage", dashboard_text)


if __name__ == "__main__":
    unittest.main()
