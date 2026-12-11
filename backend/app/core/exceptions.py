import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.schemas.common import ErrorResponse

logger = logging.getLogger(__name__)


class AppException(Exception):
    """Base domain exception handled cleanly by the global exception handler."""

    def __init__(
        self,
        message: str,
        status_code: int = 500,
        error_code: str = "internal_error",
        details: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details


class StoragePathError(AppException):
    """Raised when a storage path escapes its permitted root directory."""

    def __init__(self, message: str = "Invalid storage path") -> None:
        super().__init__(
            message=message,
            status_code=400,
            error_code="invalid_storage_path",
        )


class CompetitionNotFoundError(AppException):
    """Raised when a requested competition ID is not present in the rules registry."""

    def __init__(self, competition_id: str) -> None:
        super().__init__(
            message=f"Competition '{competition_id}' was not found in the rules registry.",
            status_code=404,
            error_code="competition_not_found",
            details={"competition_id": competition_id},
        )


class RuleNotFoundError(AppException):
    """Raised when a requested rule ID is not present in the specified competition."""

    def __init__(self, competition_id: str, rule_id: str) -> None:
        super().__init__(
            message=(
                f"Rule '{rule_id}' was not found for competition '{competition_id}'."
            ),
            status_code=404,
            error_code="rule_not_found",
            details={"competition_id": competition_id, "rule_id": rule_id},
        )


class RulesEngineError(AppException):
    """Raised when competition rule configurations fail to load or validate."""

    def __init__(self, message: str, details: Any | None = None) -> None:
        super().__init__(
            message=message,
            status_code=500,
            error_code="rules_engine_error",
            details=details,
        )


class SubmissionNotFoundError(AppException):
    """Raised when a requested submission ID does not exist."""

    def __init__(self, submission_id: str) -> None:
        super().__init__(
            message=f"Submission '{submission_id}' was not found.",
            status_code=404,
            error_code="submission_not_found",
            details={"submission_id": submission_id},
        )


class SubmissionFileNotFoundError(AppException):
    """Raised when a requested file ID does not belong to the submission."""

    def __init__(self, submission_id: str, file_id: str) -> None:
        super().__init__(
            message=(
                f"File '{file_id}' was not found in submission '{submission_id}'."
            ),
            status_code=404,
            error_code="submission_file_not_found",
            details={"submission_id": submission_id, "file_id": file_id},
        )


class SubmissionValidationError(AppException):
    """Raised when a submission upload violates size, emptiness, or structure constraints."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        error_code: str = "submission_validation_error",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status_code,
            error_code=error_code,
            details=details,
        )


class ArchiveSecurityError(AppException):
    """Raised when an uploaded archive violates security or extraction limits."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "archive_security_violation",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=400,
            error_code=reason_code,
            details=details,
        )


class SubmissionNotReadyError(AppException):
    """Raised when an operation (such as download) requires Stage 1 to finish first."""

    def __init__(self, submission_id: str, current_status: str) -> None:
        super().__init__(
            message=(
                f"Submission '{submission_id}' is currently '{current_status}' "
                "and is not ready for download."
            ),
            status_code=409,
            error_code="submission_not_ready",
            details={"submission_id": submission_id, "status": current_status},
        )


class Stage2NotFoundError(AppException):
    """Raised when Stage 2 results have not yet been generated for a submission."""

    def __init__(self, submission_id: str) -> None:
        super().__init__(
            message=f"Stage 2 audit data was not found for submission '{submission_id}'.",
            status_code=404,
            error_code="stage2_not_found",
            details={"submission_id": submission_id},
        )


class ExtractedImageNotFoundError(AppException):
    """Raised when a requested extracted image ID does not belong to the submission."""

    def __init__(self, submission_id: str, image_id: str) -> None:
        super().__init__(
            message=(
                f"Extracted image '{image_id}' was not found in submission '{submission_id}'."
            ),
            status_code=404,
            error_code="extracted_image_not_found",
            details={"submission_id": submission_id, "image_id": image_id},
        )


class Stage2NotReadyError(AppException):
    """Raised when Stage 2 cannot be triggered because Stage 1 has not completed."""

    def __init__(self, submission_id: str, current_status: str) -> None:
        super().__init__(
            message=(
                f"Cannot run Stage 2 for submission '{submission_id}' while Stage 1 status "
                f"is '{current_status}'."
            ),
            status_code=409,
            error_code="stage2_not_ready",
            details={"submission_id": submission_id, "status": current_status},
        )


class Stage5NotFoundError(AppException):
    """Raised when Stage 5 AI-assessment results have not yet been generated for a submission."""

    def __init__(self, submission_id: str) -> None:
        super().__init__(
            message=f"Stage 5 AI assessment data was not found for submission '{submission_id}'.",
            status_code=404,
            error_code="stage5_not_found",
            details={"submission_id": submission_id},
        )


class Stage5NotReadyError(AppException):
    """Raised when Stage 5 cannot be triggered because Stage 2 has not completed successfully."""

    def __init__(self, submission_id: str, stage2_status: str) -> None:
        super().__init__(
            message=(
                f"Cannot run Stage 5 AI assessment for submission '{submission_id}' while "
                f"Stage 2 status is '{stage2_status}'."
            ),
            status_code=409,
            error_code="stage5_not_ready",
            details={"submission_id": submission_id, "stage2_status": stage2_status},
        )


class Stage5ReportNotFoundError(AppException):
    """Raised when the Stage 5 AI assessment report artefact is not yet available."""

    def __init__(self, submission_id: str) -> None:
        super().__init__(
            message=f"Stage 5 AI assessment report was not found for submission '{submission_id}'.",
            status_code=404,
            error_code="stage5_report_not_found",
            details={"submission_id": submission_id},
        )


class ComplianceNotFoundError(AppException):
    """Raised when compliance evaluation results have not yet been generated for a submission."""

    def __init__(self, submission_id: str) -> None:
        super().__init__(
            message=f"Compliance evaluation data was not found for submission '{submission_id}'.",
            status_code=404,
            error_code="compliance_not_found",
            details={"submission_id": submission_id},
        )


class ComplianceNotReadyError(AppException):
    """Raised when compliance evaluation cannot run because prerequisite stages have not completed."""

    def __init__(self, submission_id: str, reason: str, details: dict[str, Any] | None = None) -> None:
        payload = {"submission_id": submission_id}
        if details:
            payload.update(details)
        super().__init__(
            message=f"Cannot run compliance evaluation for submission '{submission_id}': {reason}",
            status_code=409,
            error_code="compliance_not_ready",
            details=payload,
        )


class ComplianceReportNotFoundError(AppException):
    """Raised when the final compliance report artefact (PDF or JSON) is not yet available."""

    def __init__(self, submission_id: str, fmt: str = "pdf") -> None:
        super().__init__(
            message=(
                f"Compliance report ({fmt.upper()}) was not found for submission '{submission_id}'."
            ),
            status_code=404,
            error_code="compliance_report_not_found",
            details={"submission_id": submission_id, "format": fmt},
        )


class RuleEvaluationNotFoundError(AppException):
    """Raised when a requested rule evaluation was not found in a submission's compliance run."""

    def __init__(self, submission_id: str, rule_id: str) -> None:
        super().__init__(
            message=(
                f"Rule evaluation for '{rule_id}' was not found in submission '{submission_id}'."
            ),
            status_code=404,
            error_code="rule_evaluation_not_found",
            details={"submission_id": submission_id, "rule_id": rule_id},
        )


class EvidenceNotFoundError(AppException):
    """Raised when a requested organizer evidence record does not exist."""

    def __init__(self, evidence_id: str) -> None:
        super().__init__(
            message=f"Organizer evidence '{evidence_id}' was not found.",
            status_code=404,
            error_code="evidence_not_found",
            details={"evidence_id": evidence_id},
        )


class EvidenceValidationError(AppException):
    """Raised when organizer evidence upload, import, or metadata fails validation."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        error_code: str = "evidence_validation_error",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message=message,
            status_code=status_code,
            error_code=error_code,
            details=details,
        )


class EvidenceDuplicateError(AppException):
    """Raised when identical organizer evidence (same SHA-256) already exists in scope."""

    def __init__(
        self,
        message: str,
        *,
        existing_evidence_id: str,
        sha256: str,
        competition_id: str,
    ) -> None:
        super().__init__(
            message=message,
            status_code=409,
            error_code="duplicate_evidence",
            details={
                "existing_evidence_id": existing_evidence_id,
                "sha256": sha256,
                "competition_id": competition_id,
            },
        )


class EvidenceCompetitionMismatchError(AppException):
    """Raised when attempting to associate evidence across different competitions."""

    def __init__(
        self,
        evidence_id: str,
        evidence_competition_id: str,
        submission_id: str,
        submission_competition_id: str,
    ) -> None:
        super().__init__(
            message=(
                f"Competition isolation violation: evidence '{evidence_id}' belongs to "
                f"'{evidence_competition_id}' and cannot be associated with submission "
                f"'{submission_id}' ('{submission_competition_id}')."
            ),
            status_code=409,
            error_code="evidence_competition_mismatch",
            details={
                "evidence_id": evidence_id,
                "evidence_competition_id": evidence_competition_id,
                "submission_id": submission_id,
                "submission_competition_id": submission_competition_id,
            },
        )


class EvidenceIntegrityError(AppException):
    """Raised when stored organizer evidence fails SHA-256 integrity verification."""

    def __init__(
        self,
        evidence_id: str,
        expected_sha256: str,
        actual_sha256: str | None = None,
    ) -> None:
        super().__init__(
            message=f"Stored file integrity check failed for evidence '{evidence_id}'.",
            status_code=500,
            error_code="evidence_integrity_error",
            details={
                "evidence_id": evidence_id,
                "expected_sha256": expected_sha256,
                "actual_sha256": actual_sha256,
            },
        )


def _get_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def register_exception_handlers(app: FastAPI) -> None:
    """Register centralized JSON exception handlers on the FastAPI app."""

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        logger.warning(
            "Application exception occurred",
            extra={
                "error_code": exc.error_code,
                "status_code": exc.status_code,
                "path": request.url.path,
                "request_id": _get_request_id(request),
            },
        )
        payload = ErrorResponse(
            error_code=exc.error_code,
            message=exc.message,
            details=exc.details,
            request_id=_get_request_id(request),
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        payload = ErrorResponse(
            error_code="validation_error",
            message="Request validation failed",
            details=exc.errors(),
            request_id=_get_request_id(request),
        )
        return JSONResponse(status_code=422, content=payload.model_dump())

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        payload = ErrorResponse(
            error_code=f"http_{exc.status_code}",
            message=str(exc.detail),
            request_id=_get_request_id(request),
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled server exception",
            extra={
                "path": request.url.path,
                "method": request.method,
                "request_id": _get_request_id(request),
            },
        )
        payload = ErrorResponse(
            error_code="internal_server_error",
            message="An unexpected internal error occurred.",
            request_id=_get_request_id(request),
        )
        return JSONResponse(status_code=500, content=payload.model_dump())
