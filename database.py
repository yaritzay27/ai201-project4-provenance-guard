"""SQLite persistence helpers for submissions and audit events."""

from __future__ import annotations

import json
import hmac
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


DEFAULT_DB_PATH = Path(__file__).resolve().with_name("provenance_guard.db")


class SubmissionNotFoundError(LookupError):
    """Raised when an appeal references an unknown content ID."""


class AppealConflictError(RuntimeError):
    """Raised when a submission is already under review."""


class VerificationChallengeNotFoundError(LookupError):
    """Raised when a verification challenge does not exist."""


class VerificationChallengeExpiredError(RuntimeError):
    """Raised when a verification challenge is no longer valid."""


class VerificationChallengeUsedError(RuntimeError):
    """Raised when a verification challenge has already been completed."""


class VerificationOwnershipError(PermissionError):
    """Raised when a creator does not own a challenge or credential."""


class VerificationAnswerError(ValueError):
    """Raised when a verification challenge answer is incorrect."""


class CredentialNotFoundError(LookupError):
    """Raised when a credential does not exist or is inactive."""


def utc_timestamp() -> str:
    """Return an ISO-8601 UTC timestamp with a trailing Z."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def future_timestamp(*, minutes: int = 0, days: int = 0) -> str:
    """Return an ISO-8601 UTC timestamp a fixed duration in the future."""
    return (
        (datetime.now(timezone.utc) + timedelta(minutes=minutes, days=days))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _connect(db_path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    return connection


def init_db(db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Create the current-state and append-only audit tables."""
    with closing(_connect(db_path)) as connection:
        with connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS submissions (
                    content_id TEXT PRIMARY KEY,
                    creator_id TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    content_text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    analysis_scope TEXT NOT NULL,
                    signals_json TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    attribution TEXT NOT NULL,
                    label TEXT NOT NULL,
                    status TEXT NOT NULL,
                    credential_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id TEXT PRIMARY KEY,
                    content_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL,
                    event_data_json TEXT NOT NULL,
                    FOREIGN KEY (content_id) REFERENCES submissions (content_id)
                );

                CREATE INDEX IF NOT EXISTS idx_audit_timestamp
                    ON audit_events (timestamp DESC);

                CREATE TABLE IF NOT EXISTS verification_challenges (
                    challenge_id TEXT PRIMARY KEY,
                    creator_id TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    answer_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used_at TEXT
                );

                CREATE TABLE IF NOT EXISTS human_credentials (
                    credential_id TEXT PRIMARY KEY,
                    creator_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    verification_method TEXT NOT NULL,
                    process_description TEXT NOT NULL,
                    issued_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    challenge_id TEXT NOT NULL,
                    FOREIGN KEY (challenge_id)
                        REFERENCES verification_challenges (challenge_id)
                );

                CREATE INDEX IF NOT EXISTS idx_credentials_creator
                    ON human_credentials (creator_id, status, expires_at);
                """
            )
            submission_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(submissions)"
                ).fetchall()
            }
            if "credential_id" not in submission_columns:
                connection.execute(
                    "ALTER TABLE submissions ADD COLUMN credential_id TEXT"
                )


def record_classification(
    *,
    content_id: str,
    creator_id: str,
    content_type: str,
    content_text: str,
    metadata: dict[str, Any],
    analysis_scope: str,
    signals: dict[str, Any],
    confidence: float,
    attribution: str,
    label: str,
    weights: dict[str, float] | None = None,
    confidence_stage: str = "single_signal_placeholder",
    status: str = "classified",
    credential_id: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Save current submission state and its classification audit snapshot."""
    timestamp = utc_timestamp()
    event_id = str(uuid.uuid4())

    event = {
        "event_id": event_id,
        "event_type": "classification",
        "content_id": content_id,
        "creator_id": creator_id,
        "timestamp": timestamp,
        "content_type": content_type,
        "analysis_scope": analysis_scope,
        "attribution": attribution,
        "confidence": confidence,
        "signals": signals,
        "weights": weights
        or {
            "llm": 1.0,
            "stylometric": 0.0,
            "provenance": 0.0,
        },
        "confidence_stage": confidence_stage,
        "label": label,
        "status": status,
        "credential_id": credential_id,
    }

    with closing(_connect(db_path)) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO submissions (
                    content_id,
                    creator_id,
                    content_type,
                    content_text,
                    metadata_json,
                    analysis_scope,
                    signals_json,
                    confidence,
                    attribution,
                    label,
                    status,
                    credential_id,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    content_id,
                    creator_id,
                    content_type,
                    content_text,
                    json.dumps(metadata, ensure_ascii=False),
                    analysis_scope,
                    json.dumps(signals, ensure_ascii=False),
                    confidence,
                    attribution,
                    label,
                    status,
                    credential_id,
                    timestamp,
                    timestamp,
                ),
            )
            connection.execute(
                """
                INSERT INTO audit_events (
                    event_id,
                    content_id,
                    event_type,
                    timestamp,
                    status,
                    event_data_json
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    content_id,
                    "classification",
                    timestamp,
                    status,
                    json.dumps(event, ensure_ascii=False),
                ),
            )

    return event


def read_log(
    limit: int = 50,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Return newest structured audit events first."""
    safe_limit = max(1, min(int(limit), 100))

    with closing(_connect(db_path)) as connection:
        rows = connection.execute(
            """
            SELECT event_data_json
            FROM audit_events
            ORDER BY timestamp DESC, rowid DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    return [json.loads(row["event_data_json"]) for row in rows]


def create_verification_challenge(
    *,
    creator_id: str,
    prompt: str,
    answer_hash: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Store and return a creator-bound, short-lived verification challenge."""
    challenge_id = str(uuid.uuid4())
    created_at = utc_timestamp()
    expires_at = future_timestamp(minutes=10)

    with closing(_connect(db_path)) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO verification_challenges (
                    challenge_id,
                    creator_id,
                    prompt,
                    answer_hash,
                    created_at,
                    expires_at,
                    used_at
                )
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    challenge_id,
                    creator_id,
                    prompt,
                    answer_hash,
                    created_at,
                    expires_at,
                ),
            )

    return {
        "challenge_id": challenge_id,
        "creator_id": creator_id,
        "prompt": prompt,
        "created_at": created_at,
        "expires_at": expires_at,
    }


def complete_verification_challenge(
    *,
    challenge_id: str,
    creator_id: str,
    answer_hash: str,
    process_description: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Consume a valid challenge and issue a 30-day credential atomically."""
    completed_at = utc_timestamp()
    credential_id = str(uuid.uuid4())
    credential_expires_at = future_timestamp(days=30)
    verification_method = "interactive_challenge_and_process_attestation"

    with closing(_connect(db_path)) as connection:
        with connection:
            challenge = connection.execute(
                """
                SELECT *
                FROM verification_challenges
                WHERE challenge_id = ?
                """,
                (challenge_id,),
            ).fetchone()

            if challenge is None:
                raise VerificationChallengeNotFoundError(challenge_id)
            if challenge["creator_id"] != creator_id:
                raise VerificationOwnershipError(challenge_id)
            if challenge["used_at"] is not None:
                raise VerificationChallengeUsedError(challenge_id)
            if challenge["expires_at"] <= completed_at:
                raise VerificationChallengeExpiredError(challenge_id)
            if not hmac.compare_digest(challenge["answer_hash"], answer_hash):
                raise VerificationAnswerError(challenge_id)

            connection.execute(
                """
                UPDATE verification_challenges
                SET used_at = ?
                WHERE challenge_id = ?
                """,
                (completed_at, challenge_id),
            )
            connection.execute(
                """
                INSERT INTO human_credentials (
                    credential_id,
                    creator_id,
                    status,
                    verification_method,
                    process_description,
                    issued_at,
                    expires_at,
                    challenge_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    credential_id,
                    creator_id,
                    "active",
                    verification_method,
                    process_description,
                    completed_at,
                    credential_expires_at,
                    challenge_id,
                ),
            )

    return {
        "credential_id": credential_id,
        "creator_id": creator_id,
        "status": "active",
        "badge": "Verified Human",
        "verification_method": verification_method,
        "issued_at": completed_at,
        "expires_at": credential_expires_at,
    }


def get_valid_credential(
    *,
    credential_id: str,
    creator_id: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Return an active, unexpired credential owned by the given creator."""
    now = utc_timestamp()
    with closing(_connect(db_path)) as connection:
        credential = connection.execute(
            """
            SELECT *
            FROM human_credentials
            WHERE credential_id = ?
            """,
            (credential_id,),
        ).fetchone()

    if credential is None or credential["status"] != "active":
        raise CredentialNotFoundError(credential_id)
    if credential["creator_id"] != creator_id:
        raise VerificationOwnershipError(credential_id)
    if credential["expires_at"] <= now:
        raise CredentialNotFoundError(credential_id)

    return {
        "credential_id": credential["credential_id"],
        "creator_id": credential["creator_id"],
        "status": credential["status"],
        "badge": "Verified Human",
        "verification_method": credential["verification_method"],
        "issued_at": credential["issued_at"],
        "expires_at": credential["expires_at"],
    }


def get_analytics(
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Aggregate dashboard metrics from stored submissions and appeals."""
    with closing(_connect(db_path)) as connection:
        total_submissions = connection.execute(
            "SELECT COUNT(*) AS count FROM submissions"
        ).fetchone()["count"]
        attribution_rows = connection.execute(
            """
            SELECT attribution, COUNT(*) AS count
            FROM submissions
            GROUP BY attribution
            """
        ).fetchall()
        content_type_rows = connection.execute(
            """
            SELECT content_type, COUNT(*) AS count
            FROM submissions
            GROUP BY content_type
            """
        ).fetchall()
        average_confidence_value = connection.execute(
            "SELECT AVG(confidence) AS average FROM submissions"
        ).fetchone()["average"]
        appealed_submissions = connection.execute(
            """
            SELECT COUNT(DISTINCT content_id) AS count
            FROM audit_events
            WHERE event_type = 'appeal'
            """
        ).fetchone()["count"]
        verified_human_submissions = connection.execute(
            """
            SELECT COUNT(*) AS count
            FROM submissions
            WHERE credential_id IS NOT NULL
            """
        ).fetchone()["count"]

    attribution_counts = {
        "likely_ai": 0,
        "uncertain": 0,
        "likely_human": 0,
    }
    attribution_counts.update(
        {row["attribution"]: row["count"] for row in attribution_rows}
    )
    content_type_counts = {"text": 0, "image": 0}
    content_type_counts.update(
        {row["content_type"]: row["count"] for row in content_type_rows}
    )

    if total_submissions:
        attribution_percentages = {
            key: round(value / total_submissions * 100, 1)
            for key, value in attribution_counts.items()
        }
        appeal_rate = round(appealed_submissions / total_submissions, 4)
        verified_human_rate = round(
            verified_human_submissions / total_submissions,
            4,
        )
    else:
        attribution_percentages = {
            key: 0.0 for key in attribution_counts
        }
        appeal_rate = 0.0
        verified_human_rate = 0.0

    return {
        "generated_at": utc_timestamp(),
        "total_submissions": total_submissions,
        "attribution_counts": attribution_counts,
        "attribution_percentages": attribution_percentages,
        "content_type_counts": content_type_counts,
        "average_confidence": (
            round(float(average_confidence_value), 2)
            if average_confidence_value is not None
            else 0.0
        ),
        "appealed_submissions": appealed_submissions,
        "appeal_rate": appeal_rate,
        "verified_human_submissions": verified_human_submissions,
        "verified_human_rate": verified_human_rate,
    }


def record_appeal(
    *,
    content_id: str,
    appeal_reasoning: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Update submission status and append an appeal event atomically."""
    timestamp = utc_timestamp()
    event_id = str(uuid.uuid4())

    with closing(_connect(db_path)) as connection:
        with connection:
            submission = connection.execute(
                """
                SELECT *
                FROM submissions
                WHERE content_id = ?
                """,
                (content_id,),
            ).fetchone()

            if submission is None:
                raise SubmissionNotFoundError(content_id)
            if submission["status"] == "under_review":
                raise AppealConflictError(content_id)

            original_decision = {
                "attribution": submission["attribution"],
                "confidence": submission["confidence"],
                "label": submission["label"],
                "status": submission["status"],
                "signals": json.loads(submission["signals_json"]),
                "classification_timestamp": submission["created_at"],
            }
            event = {
                "event_id": event_id,
                "event_type": "appeal",
                "content_id": content_id,
                "creator_id": submission["creator_id"],
                "timestamp": timestamp,
                "content_type": submission["content_type"],
                "status": "under_review",
                "appeal_reasoning": appeal_reasoning,
                "original_decision": original_decision,
            }

            connection.execute(
                """
                UPDATE submissions
                SET status = ?, updated_at = ?
                WHERE content_id = ?
                """,
                ("under_review", timestamp, content_id),
            )
            connection.execute(
                """
                INSERT INTO audit_events (
                    event_id,
                    content_id,
                    event_type,
                    timestamp,
                    status,
                    event_data_json
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    content_id,
                    "appeal",
                    timestamp,
                    "under_review",
                    json.dumps(event, ensure_ascii=False),
                ),
            )

    return event
