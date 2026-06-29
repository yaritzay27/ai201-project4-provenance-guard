"""Tests for SQLite classification and audit persistence."""

import tempfile
import unittest
from pathlib import Path

from database import (
    AppealConflictError,
    SubmissionNotFoundError,
    init_db,
    read_log,
    record_appeal,
    record_classification,
)


class DatabaseTests(unittest.TestCase):
    def test_classification_is_returned_in_log(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "test.db"
            init_db(db_path)

            record_classification(
                content_id="content-1",
                creator_id="creator-1",
                content_type="text",
                content_text="Test submission.",
                metadata={},
                analysis_scope="full_text",
                signals={"llm": {"score": 0.7}},
                confidence=0.7,
                attribution="uncertain",
                label="Placeholder",
                db_path=db_path,
            )

            entries = read_log(db_path=db_path)

            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["content_id"], "content-1")
            self.assertEqual(entries[0]["signals"]["llm"]["score"], 0.7)

    def test_appeal_updates_status_and_preserves_original_decision(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "test.db"
            init_db(db_path)
            record_classification(
                content_id="content-1",
                creator_id="creator-1",
                content_type="text",
                content_text="Test submission.",
                metadata={},
                analysis_scope="full_text",
                signals={"llm": {"score": 0.7}},
                confidence=0.7,
                attribution="uncertain",
                label="Original label",
                db_path=db_path,
            )

            appeal = record_appeal(
                content_id="content-1",
                appeal_reasoning="I wrote this from my own experience.",
                db_path=db_path,
            )
            entries = read_log(db_path=db_path)

            self.assertEqual(appeal["status"], "under_review")
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0]["event_type"], "appeal")
            self.assertEqual(
                entries[0]["appeal_reasoning"],
                "I wrote this from my own experience.",
            )
            self.assertEqual(
                entries[0]["original_decision"]["label"],
                "Original label",
            )
            self.assertEqual(entries[1]["event_type"], "classification")

            with self.assertRaises(AppealConflictError):
                record_appeal(
                    content_id="content-1",
                    appeal_reasoning="A duplicate appeal should fail.",
                    db_path=db_path,
                )

    def test_unknown_appeal_content_id_raises_not_found(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "test.db"
            init_db(db_path)

            with self.assertRaises(SubmissionNotFoundError):
                record_appeal(
                    content_id="missing-content",
                    appeal_reasoning="This record does not exist.",
                    db_path=db_path,
                )


if __name__ == "__main__":
    unittest.main()
