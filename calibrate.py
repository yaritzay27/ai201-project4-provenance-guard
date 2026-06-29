"""Run the fixed Milestone 4 score-separation checks."""

from __future__ import annotations

import argparse

from dotenv import load_dotenv

from calibration_cases import TEXT_CALIBRATION_CASES
from detector import analyze_text_with_groq
from provenance import analyze_provenance
from scoring import combine_ensemble_scores, combine_two_signal_scores
from stylometry import analyze_stylometry


def run_calibration(*, live: bool) -> None:
    print(
        f"{'case':<26} {'llm':>6} {'style':>7} "
        f"{'baseline2':>9} {'ensemble3':>9} {'attribution':>14}"
    )
    print("-" * 79)

    for name, text in TEXT_CALIBRATION_CASES.items():
        stylometric = analyze_stylometry(text)

        if not live:
            print(
                f"{name:<26} {'--':>6} "
                f"{stylometric['ai_likelihood']:>7.3f} "
                f"{'--':>9} {'--':>9} {'offline-only':>14}"
            )
            continue

        llm = analyze_text_with_groq(text)
        baseline = combine_two_signal_scores(
            llm["ai_likelihood"],
            stylometric["ai_likelihood"],
        )
        provenance = analyze_provenance({})
        ensemble = combine_ensemble_scores(
            llm["ai_likelihood"],
            stylometric["ai_likelihood"],
            provenance["ai_likelihood"],
            content_type="text",
        )
        print(
            f"{name:<26} {llm['ai_likelihood']:>6.3f} "
            f"{stylometric['ai_likelihood']:>7.3f} "
            f"{baseline['confidence']:>9.2f} "
            f"{ensemble['confidence']:>9.2f} "
            f"{ensemble['attribution']:>14}"
        )


if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Inspect fixed Milestone 4 calibration cases."
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Call Groq for each case; otherwise show stylometry only.",
    )
    arguments = parser.parse_args()
    run_calibration(live=arguments.live)
