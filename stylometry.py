"""Pure-Python stylometric detection signal."""

from __future__ import annotations

import re
import statistics
from typing import Any


WORD_PATTERN = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?", re.UNICODE)
SENTENCE_SPLIT_PATTERN = re.compile(r"[.!?]+")
EXPRESSIVE_PUNCTUATION_PATTERN = re.compile(r"!+|\?+|\.{3,}|[—–]|-{2,}")


def clamp(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    return max(minimum, min(float(value), maximum))


def _moving_average_type_token_ratio(
    words: list[str],
    window_size: int = 25,
) -> float:
    if not words:
        return 0.0

    actual_window = min(window_size, len(words))
    window_count = len(words) - actual_window + 1
    ratios = [
        len(set(words[index : index + actual_window])) / actual_window
        for index in range(window_count)
    ]
    return sum(ratios) / len(ratios)


def analyze_stylometry(text: str) -> dict[str, Any]:
    """Return a structural AI-likelihood score and its supporting metrics."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string.")

    normalized_text = text.strip()
    words = [match.group(0).lower() for match in WORD_PATTERN.finditer(normalized_text)]
    sentences = [
        sentence.strip()
        for sentence in SENTENCE_SPLIT_PATTERN.split(normalized_text)
        if sentence.strip()
    ]

    word_count = len(words)
    sentence_count = len(sentences)
    sentence_lengths = [
        len(WORD_PATTERN.findall(sentence))
        for sentence in sentences
        if WORD_PATTERN.search(sentence)
    ]

    if sentence_lengths:
        mean_sentence_length = statistics.fmean(sentence_lengths)
        sentence_length_std = statistics.pstdev(sentence_lengths)
        sentence_cv = (
            sentence_length_std / mean_sentence_length
            if mean_sentence_length
            else 0.0
        )
    else:
        mean_sentence_length = 0.0
        sentence_length_std = 0.0
        sentence_cv = 0.0

    mattr = _moving_average_type_token_ratio(words)
    expressive_events = len(
        EXPRESSIVE_PUNCTUATION_PATTERN.findall(normalized_text)
    )
    expressive_punctuation_rate = (
        expressive_events / sentence_count if sentence_count else 0.0
    )

    sentence_uniformity = clamp((0.60 - sentence_cv) / 0.50)
    lexical_uniformity = clamp((0.95 - mattr) / 0.08)
    high_variety_alternative = clamp((mattr - 0.60) / 0.30)
    punctuation_regularity = 1.0 - clamp(expressive_punctuation_rate)

    raw_score = (
        (0.50 * sentence_uniformity)
        + (0.30 * lexical_uniformity)
        + (0.20 * punctuation_regularity)
    )
    reliability = min(
        1.0,
        word_count / 60,
        sentence_count / 3,
    )
    final_score = 0.5 + reliability * (raw_score - 0.5)

    return {
        "ai_likelihood": clamp(final_score),
        "raw_score": clamp(raw_score),
        "reliability": clamp(reliability),
        "metrics": {
            "word_count": word_count,
            "sentence_count": sentence_count,
            "sentence_lengths": sentence_lengths,
            "mean_sentence_length": mean_sentence_length,
            "sentence_length_std": sentence_length_std,
            "sentence_cv": sentence_cv,
            "mattr": mattr,
            "expressive_punctuation_events": expressive_events,
            "expressive_punctuation_rate": expressive_punctuation_rate,
        },
        "subscores": {
            "sentence_uniformity": sentence_uniformity,
            "lexical_uniformity": lexical_uniformity,
            "high_variety_alternative": high_variety_alternative,
            "punctuation_regularity": punctuation_regularity,
        },
    }
