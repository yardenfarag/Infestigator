"""Turns every error into the same JSON shape.

Whatever goes wrong, the client receives::

    {"error": {"code": "rate_limited", "message": "...", "correlation_id": "..."}}

One shape means the web app needs one piece of error-handling code, and the correlation ID in the
body lets a player's bug report be matched to our logs.
"""

from http import HTTPStatus
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from infestigator_common import CORRELATION_HEADER, Boundary, BoundaryError, get_correlation_id

log = structlog.get_logger(__name__)

_CODES_BY_STATUS: dict[int, str] = {
    HTTPStatus.UNAUTHORIZED: "unauthorized",
    HTTPStatus.NOT_FOUND: "not_found",
    HTTPStatus.METHOD_NOT_ALLOWED: "method_not_allowed",
    HTTPStatus.REQUEST_ENTITY_TOO_LARGE: "payload_too_large",
    HTTPStatus.TOO_MANY_REQUESTS: "rate_limited",
}


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build an error response in the standard shape.

    Args:
        status_code: HTTP status to return.
        code: Short machine-readable name of the error, for example ``"rate_limited"``.
        message: Human-readable explanation, safe to show to a player.
        details: Optional list of specific problems, used for validation errors.
        headers: Optional extra response headers, for example ``Retry-After``.
    """
    correlation_id = get_correlation_id()
    error: dict[str, Any] = {"code": code, "message": message, "correlation_id": correlation_id}
    if details is not None:
        error["details"] = details
    response_headers = dict(headers or {})
    if correlation_id is not None:
        # Usually the middleware adds this header. Unhandled errors bypass the middleware's
        # response hook, so it is set here as well.
        response_headers[CORRELATION_HEADER] = correlation_id
    # int(): callers may pass an HTTPStatus member; the response and the request log want a number.
    return JSONResponse({"error": error}, status_code=int(status_code), headers=response_headers)


async def _handle_http_exception(_request: Request, exc: Exception) -> JSONResponse:
    """Format errors raised on purpose with a status code, such as 404 or 429."""
    assert isinstance(exc, StarletteHTTPException)
    code = _CODES_BY_STATUS.get(exc.status_code, "http_error")
    return error_response(
        exc.status_code, code, str(exc.detail), headers=dict(exc.headers or {}) or None
    )


async def _handle_validation_error(_request: Request, exc: Exception) -> JSONResponse:
    """Format a request that failed validation, listing each invalid field."""
    assert isinstance(exc, RequestValidationError)
    details = [
        {"field": ".".join(str(part) for part in error["loc"]), "problem": error["msg"]}
        for error in exc.errors()
    ]
    return error_response(
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "validation_error",
        "The request is not valid.",
        details=details,
    )


async def _handle_boundary_error(_request: Request, exc: Exception) -> JSONResponse:
    """Format a failure of something we depend on, such as Redis being down."""
    assert isinstance(exc, BoundaryError)
    log.error("dependency_failed", error=exc.formatted, boundary=exc.boundary.name)
    return error_response(
        HTTPStatus.SERVICE_UNAVAILABLE,
        "dependency_unavailable",
        "A service we depend on is not responding. Please try again shortly.",
    )


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Format any error nobody anticipated. The client gets no internal details."""
    route = request.scope.get("route")
    function_name = getattr(route, "name", None) or request.url.path
    log.error(
        "unexpected_error",
        error=BoundaryError(Boundary.ROUTE, function_name, exc).formatted,
        exc_info=exc,
    )
    return error_response(
        HTTPStatus.INTERNAL_SERVER_ERROR,
        "internal_error",
        "Something went wrong on our side.",
    )


def register_error_handlers(app: FastAPI) -> None:
    """Attach all error handlers to the app."""
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(BoundaryError, _handle_boundary_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
