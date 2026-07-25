"""Translation of typed application failures into sanitized HTTP responses.

Only the curated public message and error code cross this boundary. Exception
chains, absolute paths, SQL, and Elasticsearch payloads stay on this machine and
in the local log.
"""

from __future__ import annotations

from typing import Final

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import JSONResponse

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import (
    AuthenticationError,
    ConsentRequiredError,
    DependencyUnavailableError,
    EmptyDocumentError,
    IndexingPausedError,
    LocalKnowledgeError,
    PathSecurityError,
    RootNotFoundError,
    RootOverlapError,
    SchemaMismatchError,
    SourceNotFoundError,
    SourceTooLargeError,
    UnsupportedSourceError,
    ValidationError,
)

_LOGGER = get_logger("http.errors")

_STATUS_BY_ERROR: Final[dict[type[LocalKnowledgeError], int]] = {
    AuthenticationError: status.HTTP_401_UNAUTHORIZED,
    ConsentRequiredError: status.HTTP_403_FORBIDDEN,
    PathSecurityError: status.HTTP_403_FORBIDDEN,
    RootNotFoundError: status.HTTP_404_NOT_FOUND,
    SourceNotFoundError: status.HTTP_404_NOT_FOUND,
    RootOverlapError: status.HTTP_409_CONFLICT,
    SchemaMismatchError: status.HTTP_409_CONFLICT,
    IndexingPausedError: status.HTTP_409_CONFLICT,
    ValidationError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedSourceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    EmptyDocumentError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SourceTooLargeError: status.HTTP_413_CONTENT_TOO_LARGE,
    DependencyUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def status_for(error: LocalKnowledgeError) -> int:
    for error_type in type(error).__mro__:
        if error_type in _STATUS_BY_ERROR:
            return _STATUS_BY_ERROR[error_type]
    return status.HTTP_500_INTERNAL_SERVER_ERROR


def error_response(error: LocalKnowledgeError) -> JSONResponse:
    return JSONResponse(
        status_code=status_for(error),
        content={"error": {"code": error.code, "message": error.public_message}},
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(LocalKnowledgeError)
    async def handle_known(request: Request, error: Exception) -> Response:
        if not isinstance(error, LocalKnowledgeError):  # pragma: no cover - typing
            raise error
        log_event(_LOGGER, 30, "request_rejected", error_code=error.code)
        return error_response(error)

    @app.exception_handler(ValueError)
    async def handle_value_error(request: Request, error: Exception) -> Response:
        # Domain constructors raise ValueError for invalid values. The message is
        # written for the user, but it is replaced anyway to keep the boundary
        # narrow and the wire shape uniform.
        log_event(_LOGGER, 30, "request_invalid", error_code="validation_error")
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "The request contained an invalid value",
                }
            },
        )
