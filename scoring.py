"""Confidence scoring and conservative attribution thresholds."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any


TWO_SIGNAL_WEIGHTS = {
    "llm": 0.60,
    "stylometric": 0.40,
}

ENSEMBLE_WEIGHTS = {
    "text": {
        "llm": 0.50,
        "stylometric": 0.35,
        "provenance": 0.15,
    },
    "image": {
        "llm": 0.15,
        "stylometric": 0.05,
        "provenance": 0.80,
    },
}


def _validated_score(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number.")
    return max(0.0, min(float(value), 1.0))


def canonical_score(raw_score: float) -> float:
    """Quantize one clamped score using decimal half-up rounding."""
    clamped = _validated_score("raw_score", raw_score)
    return float(
        Decimal(str(clamped)).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
    )


def attribution_from_score(score: float) -> str:
    """Map one canonical AI-likelihood score to the planned attribution."""
    canonical = canonical_score(score)
    if canonical <= 0.25:
        return "likely_human"
    if canonical >= 0.80:
        return "likely_ai"
    return "uncertain"


def combine_two_signal_scores(
    llm_score: float,
    stylometric_score: float,
) -> dict[str, Any]:
    """Combine the required two text signals using the M4 baseline weights."""
    normalized_llm = _validated_score("llm_score", llm_score)
    normalized_stylometric = _validated_score(
        "stylometric_score",
        stylometric_score,
    )
    raw_confidence = (
        TWO_SIGNAL_WEIGHTS["llm"] * normalized_llm
        + TWO_SIGNAL_WEIGHTS["stylometric"] * normalized_stylometric
    )
    confidence = canonical_score(raw_confidence)

    return {
        "raw_confidence": raw_confidence,
        "confidence": confidence,
        "attribution": attribution_from_score(confidence),
        "weights": dict(TWO_SIGNAL_WEIGHTS),
        "confidence_stage": "two_signal_baseline",
    }


def combine_ensemble_scores(
    llm_score: float,
    stylometric_score: float,
    provenance_score: float,
    *,
    content_type: str,
) -> dict[str, Any]:
    """Combine all three independent signals with content-specific weights."""
    if content_type not in ENSEMBLE_WEIGHTS:
        raise ValueError("content_type must be 'text' or 'image'.")

    normalized_scores = {
        "llm": _validated_score("llm_score", llm_score),
        "stylometric": _validated_score(
            "stylometric_score",
            stylometric_score,
        ),
        "provenance": _validated_score(
            "provenance_score",
            provenance_score,
        ),
    }
    weights = ENSEMBLE_WEIGHTS[content_type]
    raw_confidence = sum(
        weights[signal_name] * score
        for signal_name, score in normalized_scores.items()
    )
    confidence = canonical_score(raw_confidence)

    return {
        "raw_confidence": raw_confidence,
        "confidence": confidence,
        "attribution": attribution_from_score(confidence),
        "weights": dict(weights),
        "confidence_stage": "three_signal_ensemble",
    }
