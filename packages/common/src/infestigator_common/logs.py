"""JSON logging, set up the same way in every service.

Each log line is one JSON object with the time, level, service name, correlation ID and any extra
fields. JSON lines are what log tools index, so "show me everything for correlation ID X" is a
simple query.

Two kinds of log calls exist in a Python process: ours, made through structlog, and those of
libraries (for example the uvicorn web server), made through Python's built-in ``logging``. This
setup sends both through the same pipeline so every line has the same shape.
"""

import logging
import sys

import structlog
from structlog.typing import EventDict, Processor, WrappedLogger

from infestigator_common.correlation import get_correlation_id


def _add_correlation_id(_logger: WrappedLogger, _method: str, event: EventDict) -> EventDict:
    """Add the current correlation ID to a log line, when there is one."""
    correlation_id = get_correlation_id()
    if correlation_id is not None:
        event["correlation_id"] = correlation_id
    return event


def configure_logging(service: str, level: str = "INFO") -> None:
    """Set up JSON logging for the whole process. Call once, at startup.

    Args:
        service: Name of the service, added to every line as ``service``.
        level: Lowest level to output, for example ``"INFO"`` or ``"DEBUG"``.
    """

    def add_service(_logger: WrappedLogger, _method: str, event: EventDict) -> EventDict:
        """Add the service name to a log line."""
        event["service"] = service
        return event

    # Steps applied to every line, whether it came from structlog or from a library.
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        _add_correlation_id,
        add_service,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.format_exc_info,
    ]

    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    # The HTTP client logs one INFO line per request it makes. Those calls already show in our
    # own lines ("llm_call" in the game service, "request_finished" in the gateway), so only its
    # warnings and errors are kept.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
