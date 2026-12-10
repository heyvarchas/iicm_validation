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
