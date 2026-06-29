"""Structured provenance-metadata detection signal."""

from __future__ import annotations

from typing import Any


KNOWN_GENERATOR_INDICATORS = (
    "midjourney",
    "dall-e",
    "dalle",
    "stable diffusion",
    "firefly",
    "flux",
    "comfyui",
    "automatic1111",
)


def _non_empty_string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def analyze_provenance(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Score explicit origin evidence without treating absence as human proof."""
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be a JSON object.")

    generator = _non_empty_string(metadata.get("generator"))
    software = _non_empty_string(metadata.get("software"))
    capture_device = _non_empty_string(metadata.get("capture_device"))

    credential = metadata.get("credential", {})
    if not isinstance(credential, dict):
        credential = {}
    credential_claim = str(credential.get("claim", "")).strip().lower()
    credential_verified = (
        credential.get("verified") is True
        and credential.get("issuer") == "provenance_guard"
    )

    ai_indicators: list[str] = []
    if generator:
        ai_indicators.append(f"generator field: {generator}")

    if software:
        normalized_software = software.lower()
        matched_generators = [
            indicator
            for indicator in KNOWN_GENERATOR_INDICATORS
            if indicator in normalized_software
        ]
        ai_indicators.extend(
            f"generator software indicator: {indicator}"
            for indicator in matched_generators
        )

    if credential_verified and credential_claim == "ai_generated":
        ai_indicators.append("verified credential claim: ai_generated")

    verified_human = (
        credential_verified and credential_claim == "human_created"
    )

    if ai_indicators and verified_human:
        return {
            "ai_likelihood": 0.5,
            "evidence_level": "conflicting",
            "indicators": ai_indicators
            + ["verified credential claim: human_created"],
        }

    if ai_indicators:
        return {
            "ai_likelihood": 0.98,
            "evidence_level": "strong",
            "indicators": ai_indicators,
        }

    if verified_human:
        return {
            "ai_likelihood": 0.02,
            "evidence_level": "strong",
            "indicators": ["verified credential claim: human_created"],
        }

    if capture_device:
        return {
            "ai_likelihood": 0.40,
            "evidence_level": "weak",
            "indicators": [f"capture device: {capture_device}"],
        }

    return {
        "ai_likelihood": 0.5,
        "evidence_level": "none",
        "indicators": [],
    }
