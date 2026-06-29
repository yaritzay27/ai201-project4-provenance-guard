"""Reader-facing transparency label generation."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from scoring import attribution_from_score, canonical_score


def _whole_percent(value: float) -> int:
    return int(
        Decimal(str(value * 100)).quantize(
            Decimal("1"),
            rounding=ROUND_HALF_UP,
        )
    )


def generate_transparency_label(score: float) -> dict[str, Any]:
    """Return the exact planned label variant for one confidence score."""
    canonical = canonical_score(score)
    attribution = attribution_from_score(canonical)
    ai_percent = _whole_percent(canonical)
    human_percent = _whole_percent(1.0 - canonical)

    if attribution == "likely_ai":
        label = (
            "AI involvement likely — Automated analysis found strong patterns "
            "associated with AI-generated content "
            f"(AI-likelihood estimate: {ai_percent}%). This is an estimate, "
            "not proof, and the creator may appeal."
        )
    elif attribution == "likely_human":
        label = (
            "Human authorship likely — Automated analysis found strong patterns "
            "associated with human-created content "
            f"(human-likelihood estimate: {human_percent}%). This is an "
            "estimate, not proof."
        )
    else:
        label = (
            "Origin uncertain — Automated analysis could not reliably determine "
            "whether this content was created by a human or AI "
            f"(AI-likelihood estimate: {ai_percent}%). Treat this result as "
            "inconclusive."
        )

    return {
        "attribution": attribution,
        "label": label,
        "ai_percent": ai_percent,
        "human_percent": human_percent,
    }
