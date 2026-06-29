"""Server-managed Verified Human credential workflow."""

from __future__ import annotations

import hashlib
import secrets
from pathlib import Path
from typing import Any

from database import (
    DEFAULT_DB_PATH,
    complete_verification_challenge,
    create_verification_challenge,
)


CHALLENGES = (
    ("Type the word ORIGIN in lowercase.", "origin"),
    ("What is seven plus five? Enter digits only.", "12"),
    ("Type the second word in: human made work", "made"),
)


def normalize_challenge_answer(answer: str) -> str:
    """Normalize harmless spacing and case differences in a challenge answer."""
    return " ".join(answer.strip().lower().split())


def hash_challenge_answer(answer: str) -> str:
    """Hash a normalized challenge answer so plaintext is not stored."""
    normalized = normalize_challenge_answer(answer)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def issue_verification_challenge(
    *,
    creator_id: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Choose and persist a short-lived verification challenge."""
    prompt, answer = secrets.choice(CHALLENGES)
    return create_verification_challenge(
        creator_id=creator_id,
        prompt=prompt,
        answer_hash=hash_challenge_answer(answer),
        db_path=db_path,
    )


def verify_challenge_and_issue_credential(
    *,
    challenge_id: str,
    creator_id: str,
    challenge_answer: str,
    process_description: str,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Validate a response and issue the creator's 30-day credential."""
    return complete_verification_challenge(
        challenge_id=challenge_id,
        creator_id=creator_id,
        answer_hash=hash_challenge_answer(challenge_answer),
        process_description=process_description,
        db_path=db_path,
    )


def credential_display(credential: dict[str, Any]) -> dict[str, Any]:
    """Build the public certificate/badge representation for a submission."""
    return {
        "credential_id": credential["credential_id"],
        "status": credential["status"],
        "badge": "Verified Human",
        "display_text": (
            "Verified Human — creator completed the Provenance Guard "
            "verification step."
        ),
        "verification_method": credential["verification_method"],
        "issued_at": credential["issued_at"],
        "expires_at": credential["expires_at"],
    }
