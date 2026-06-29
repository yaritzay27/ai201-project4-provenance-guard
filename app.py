"""Flask API for Provenance Guard."""

from __future__ import annotations

import json
import uuid

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from database import (
    DEFAULT_DB_PATH,
    AppealConflictError,
    CredentialNotFoundError,
    SubmissionNotFoundError,
    VerificationAnswerError,
    VerificationChallengeExpiredError,
    VerificationChallengeNotFoundError,
    VerificationChallengeUsedError,
    VerificationOwnershipError,
    get_analytics,
    get_valid_credential,
    init_db,
    read_log,
    record_appeal,
    record_classification,
)
from credentials import (
    credential_display,
    issue_verification_challenge,
    verify_challenge_and_issue_credential,
)
from dashboard import render_dashboard
from detector import DetectionServiceError, analyze_text_with_groq
from labels import generate_transparency_label
from provenance import analyze_provenance
from scoring import combine_ensemble_scores
from stylometry import analyze_stylometry


load_dotenv()

SUBMIT_RATE_LIMIT = "10 per minute;100 per day"


def error_response(code: str, message: str, status_code: int):
    """Return errors in one predictable JSON shape."""
    return (
        jsonify({"error": {"code": code, "message": message}}),
        status_code,
    )


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=str(DEFAULT_DB_PATH),
        DETECTOR=analyze_text_with_groq,
        STYLOMETRIC_DETECTOR=analyze_stylometry,
        PROVENANCE_DETECTOR=analyze_provenance,
        RATELIMIT_ENABLED=True,
        RATELIMIT_STORAGE_URI="memory://",
    )

    if test_config:
        app.config.update(test_config)

    init_db(app.config["DATABASE"])
    limiter = Limiter(
        get_remote_address,
        app=app,
        default_limits=[],
        storage_uri=app.config["RATELIMIT_STORAGE_URI"],
        enabled=app.config["RATELIMIT_ENABLED"],
    )

    @app.errorhandler(429)
    def rate_limit_exceeded(_error):
        return error_response(
            "rate_limit_exceeded",
            "Submission limit exceeded. Try again after the rate limit resets.",
            429,
        )

    @app.route("/", methods=["GET"])
    def home():
        return jsonify(
            {
                "name": "Provenance Guard",
                "status": "running",
                "milestone": 6,
            }
        )

    @app.route("/verification/challenge", methods=["POST"])
    def verification_challenge():
        if not request.is_json:
            return error_response(
                "invalid_content_type",
                "Request body must use application/json.",
                400,
            )
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error_response(
                "invalid_json",
                "Request body must be a valid JSON object.",
                400,
            )

        creator_id = data.get("creator_id")
        if (
            not isinstance(creator_id, str)
            or not creator_id.strip()
            or len(creator_id.strip()) > 100
        ):
            return error_response(
                "invalid_creator_id",
                "creator_id must be a non-empty string of at most 100 characters.",
                400,
            )

        challenge = issue_verification_challenge(
            creator_id=creator_id.strip(),
            db_path=app.config["DATABASE"],
        )
        return jsonify(challenge), 201

    @app.route("/verification/complete", methods=["POST"])
    def verification_complete():
        if not request.is_json:
            return error_response(
                "invalid_content_type",
                "Request body must use application/json.",
                400,
            )
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error_response(
                "invalid_json",
                "Request body must be a valid JSON object.",
                400,
            )

        creator_id = data.get("creator_id")
        challenge_id = data.get("challenge_id")
        challenge_answer = data.get("challenge_answer")
        process_description = data.get("process_description")

        if (
            not isinstance(creator_id, str)
            or not creator_id.strip()
            or len(creator_id.strip()) > 100
        ):
            return error_response(
                "invalid_creator_id",
                "creator_id must be a non-empty string of at most 100 characters.",
                400,
            )
        if not isinstance(challenge_id, str) or not challenge_id.strip():
            return error_response(
                "invalid_challenge_id",
                "challenge_id must be a non-empty string.",
                400,
            )
        if not isinstance(challenge_answer, str) or not challenge_answer.strip():
            return error_response(
                "invalid_challenge_answer",
                "challenge_answer must be a non-empty string.",
                400,
            )
        if (
            not isinstance(process_description, str)
            or not 20 <= len(process_description.strip()) <= 1_000
        ):
            return error_response(
                "invalid_process_description",
                "process_description must contain between 20 and 1,000 characters.",
                400,
            )
        if data.get("human_attestation") is not True:
            return error_response(
                "human_attestation_required",
                "human_attestation must be true to issue a credential.",
                400,
            )

        try:
            credential = verify_challenge_and_issue_credential(
                challenge_id=challenge_id.strip(),
                creator_id=creator_id.strip(),
                challenge_answer=challenge_answer,
                process_description=process_description.strip(),
                db_path=app.config["DATABASE"],
            )
        except VerificationChallengeNotFoundError:
            return error_response(
                "challenge_not_found",
                "No verification challenge exists for that challenge_id.",
                404,
            )
        except VerificationOwnershipError:
            return error_response(
                "challenge_owner_mismatch",
                "This challenge belongs to a different creator.",
                403,
            )
        except VerificationChallengeUsedError:
            return error_response(
                "challenge_already_used",
                "This verification challenge has already been completed.",
                409,
            )
        except VerificationChallengeExpiredError:
            return error_response(
                "challenge_expired",
                "This verification challenge has expired.",
                400,
            )
        except VerificationAnswerError:
            return error_response(
                "incorrect_challenge_answer",
                "The verification challenge answer is incorrect.",
                400,
            )

        return jsonify(credential), 201

    @app.route("/submit", methods=["POST"])
    @limiter.limit(SUBMIT_RATE_LIMIT)
    def submit():
        if not request.is_json:
            return error_response(
                "invalid_content_type",
                "Request body must use application/json.",
                400,
            )

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error_response(
                "invalid_json",
                "Request body must be a valid JSON object.",
                400,
            )

        content_type = data.get("content_type", "text")
        if content_type not in {"text", "image"}:
            return error_response(
                "unsupported_content_type",
                "content_type must be 'text' or 'image'.",
                400,
            )

        creator_id = data.get("creator_id")
        metadata = data.get("metadata", {})

        if not isinstance(creator_id, str) or not creator_id.strip():
            return error_response(
                "invalid_creator_id",
                "creator_id must be a non-empty string.",
                400,
            )
        if len(creator_id.strip()) > 100:
            return error_response(
                "creator_id_too_long",
                "creator_id must contain no more than 100 characters.",
                400,
            )
        if not isinstance(metadata, dict):
            return error_response(
                "invalid_metadata",
                "metadata must be a JSON object when provided.",
                400,
            )
        serialized_metadata = json.dumps(metadata, ensure_ascii=False)
        if len(serialized_metadata) > 10_000:
            return error_response(
                "metadata_too_large",
                "serialized metadata must contain no more than 10,000 characters.",
                400,
            )

        human_credential_id = data.get("human_credential_id")
        if human_credential_id is not None and (
            not isinstance(human_credential_id, str)
            or not human_credential_id.strip()
            or len(human_credential_id.strip()) > 100
        ):
            return error_response(
                "invalid_human_credential_id",
                "human_credential_id must be a non-empty string of at most "
                "100 characters.",
                400,
            )

        validated_credential = None
        analysis_metadata = dict(metadata)
        analysis_metadata.pop("credential", None)
        if human_credential_id is not None:
            try:
                validated_credential = get_valid_credential(
                    credential_id=human_credential_id.strip(),
                    creator_id=creator_id.strip(),
                    db_path=app.config["DATABASE"],
                )
            except CredentialNotFoundError:
                return error_response(
                    "credential_not_found",
                    "The Verified Human credential is invalid or expired.",
                    400,
                )
            except VerificationOwnershipError:
                return error_response(
                    "credential_owner_mismatch",
                    "This Verified Human credential belongs to another creator.",
                    403,
                )

            analysis_metadata["credential"] = {
                "credential_id": validated_credential["credential_id"],
                "claim": "human_created",
                "verified": True,
                "issuer": "provenance_guard",
            }

        if content_type == "text":
            analysis_text = data.get("text")
            analysis_scope = "full_text"
            max_length = 10_000
            field_name = "text"
        else:
            analysis_text = data.get("description")
            analysis_scope = "image_description_and_metadata"
            max_length = 2_000
            field_name = "description"

        if not isinstance(analysis_text, str) or not analysis_text.strip():
            return error_response(
                f"invalid_{field_name}",
                f"{field_name} must be a non-empty string.",
                400,
            )
        if len(analysis_text) > max_length:
            return error_response(
                f"{field_name}_too_long",
                f"{field_name} must contain no more than "
                f"{max_length:,} characters.",
                400,
            )

        content_id = str(uuid.uuid4())
        try:
            llm_result = app.config["DETECTOR"](analysis_text.strip())
        except DetectionServiceError:
            return error_response(
                "detection_service_unavailable",
                "The attribution service is temporarily unavailable. "
                "Please try again later.",
                503,
            )

        stylometric_result = app.config["STYLOMETRIC_DETECTOR"](
            analysis_text.strip()
        )
        provenance_result = app.config["PROVENANCE_DETECTOR"](
            analysis_metadata
        )
        score_result = combine_ensemble_scores(
            llm_result["ai_likelihood"],
            stylometric_result["ai_likelihood"],
            provenance_result["ai_likelihood"],
            content_type=content_type,
        )
        confidence = score_result["confidence"]
        attribution = score_result["attribution"]
        label_result = generate_transparency_label(confidence)
        label = label_result["label"]
        signals = {
            "llm": {
                "score": llm_result["ai_likelihood"],
                "rationale": llm_result["rationale"],
                "indicators": llm_result["indicators"],
                "model": llm_result["model"],
                "status": "complete",
            },
            "stylometric": {
                "score": stylometric_result["ai_likelihood"],
                "raw_score": stylometric_result["raw_score"],
                "reliability": stylometric_result["reliability"],
                "metrics": stylometric_result["metrics"],
                "subscores": stylometric_result["subscores"],
                "status": "complete",
            },
            "provenance": {
                "score": provenance_result["ai_likelihood"],
                "evidence_level": provenance_result["evidence_level"],
                "indicators": provenance_result["indicators"],
                "status": "complete",
            },
        }

        record_classification(
            content_id=content_id,
            creator_id=creator_id.strip(),
            content_type=content_type,
            content_text=analysis_text.strip(),
            metadata=analysis_metadata,
            analysis_scope=analysis_scope,
            signals=signals,
            confidence=confidence,
            attribution=attribution,
            label=label,
            weights=score_result["weights"],
            confidence_stage=score_result["confidence_stage"],
            credential_id=(
                validated_credential["credential_id"]
                if validated_credential
                else None
            ),
            db_path=app.config["DATABASE"],
        )

        return jsonify(
            {
                "content_id": content_id,
                "content_type": content_type,
                "analysis_scope": analysis_scope,
                "attribution": attribution,
                "confidence": confidence,
                "label": label,
                "status": "classified",
                "confidence_stage": score_result["confidence_stage"],
                "provenance_certificate": (
                    credential_display(validated_credential)
                    if validated_credential
                    else None
                ),
                "signals": {
                    "llm_score": llm_result["ai_likelihood"],
                    "stylometric_score": stylometric_result["ai_likelihood"],
                    "provenance_score": provenance_result["ai_likelihood"],
                },
            }
        )

    @app.route("/appeal", methods=["POST"])
    def appeal():
        if not request.is_json:
            return error_response(
                "invalid_content_type",
                "Request body must use application/json.",
                400,
            )

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return error_response(
                "invalid_json",
                "Request body must be a valid JSON object.",
                400,
            )

        content_id = data.get("content_id")
        reasoning = data.get("creator_reasoning")

        if not isinstance(content_id, str) or not content_id.strip():
            return error_response(
                "invalid_content_id",
                "content_id must be a non-empty string.",
                400,
            )
        if not isinstance(reasoning, str) or not 10 <= len(reasoning.strip()) <= 2_000:
            return error_response(
                "invalid_creator_reasoning",
                "creator_reasoning must contain between 10 and 2,000 characters.",
                400,
            )

        try:
            record_appeal(
                content_id=content_id.strip(),
                appeal_reasoning=reasoning.strip(),
                db_path=app.config["DATABASE"],
            )
        except SubmissionNotFoundError:
            return error_response(
                "content_not_found",
                "No submission exists for that content_id.",
                404,
            )
        except AppealConflictError:
            return error_response(
                "appeal_already_under_review",
                "This submission is already under review.",
                409,
            )

        return jsonify(
            {
                "content_id": content_id.strip(),
                "status": "under_review",
                "message": (
                    "Appeal received. The original automated attribution remains "
                    "recorded and is now under review."
                ),
                "review_notice": (
                    "This automated attribution is under review following a "
                    "creator appeal."
                ),
            }
        )

    @app.route("/log", methods=["GET"])
    def view_log():
        raw_limit = request.args.get("limit", "50")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return error_response(
                "invalid_limit",
                "limit must be an integer between 1 and 100.",
                400,
            )

        if not 1 <= limit <= 100:
            return error_response(
                "invalid_limit",
                "limit must be an integer between 1 and 100.",
                400,
            )

        return jsonify(
            {
                "entries": read_log(
                    limit=limit,
                    db_path=app.config["DATABASE"],
                )
            }
        )

    @app.route("/analytics", methods=["GET"])
    def analytics():
        return jsonify(get_analytics(db_path=app.config["DATABASE"]))

    @app.route("/dashboard", methods=["GET"])
    def dashboard():
        metrics = get_analytics(db_path=app.config["DATABASE"])
        return render_dashboard(metrics), 200, {"Content-Type": "text/html; charset=utf-8"}

    return app


app = create_app()


if __name__ == "__main__":
    app.run(port=5000, debug=True, use_reloader=False)
