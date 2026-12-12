"""Middleware that gives every request a correlation ID and logs it once when it finishes."""

import time

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from infestigator_common import (
    CORRELATION_HEADER,
    is_valid_correlation_id,
    new_correlation_id,
    set_correlation_id,
)

log = structlog.get_logger(__name__)


class RequestContextMiddleware:
    """Sets the correlation ID for a request, returns it in the response and logs the request.

    This is a "pure ASGI" middleware: a class that wraps the app and is called with the raw
    request (``scope``), a way to read the body (``receive``) and a way to write the response
    (``send``). ASGI is the standard interface between Python web servers and web frameworks.
    It is written this way, and not with FastAPI's simpler ``@app.middleware`` decorator, because
    that decorator runs the app in a separate task, and a ``ContextVar`` set there would not be
    visible to the route handler in every case.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the next ASGI app in the chain."""
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one connection. Only HTTP requests get a correlation ID and a log line."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get(CORRELATION_HEADER)
        correlation_id = (
            incoming if incoming and is_valid_correlation_id(incoming) else new_correlation_id()
        )
        set_correlation_id(correlation_id)

        started = time.perf_counter()
        status_code = 500  # what the client gets if the app fails before sending a response

        async def send_with_correlation_id(message: Message) -> None:
            """Add the correlation ID header to the response and remember its status code."""
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)[CORRELATION_HEADER] = correlation_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_correlation_id)
        finally:
            log.info(
                "request_finished",
                method=scope["method"],
                path=scope["path"],
                status_code=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
