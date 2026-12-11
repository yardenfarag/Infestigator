"""The correlation ID: one ID that follows a request through every service.

When a player clicks something, the gateway gives that HTTP request an ID. The ID is then copied
into every log line, queue message and workflow that results from the click. Searching the logs
for that one ID shows the whole story across all services.

The current ID is kept in a ``ContextVar``. That is Python's equivalent of Node's
``AsyncLocalStorage``: a variable whose value belongs to the current async task, so two requests
being handled at the same time each see their own ID without passing it through every function.
"""

import re
from contextvars import ContextVar
from typing import Final
from uuid import uuid4

from infestigator_contracts import CORRELATION_ID_PATTERN

CORRELATION_HEADER: Final = "X-Correlation-ID"
"""The HTTP header that carries the correlation ID in requests and responses."""

_PATTERN: Final = re.compile(CORRELATION_ID_PATTERN)
_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def new_correlation_id() -> str:
    """Create a fresh, random correlation ID."""
    return str(uuid4())


def is_valid_correlation_id(value: str) -> bool:
    """Say whether a caller-supplied value is acceptable as a correlation ID.

    Values from outside are untrusted. Anything that does not match the pattern (too long, line
    breaks, odd characters) is rejected so it cannot be used to forge or flood log lines.
    """
    return _PATTERN.fullmatch(value) is not None


def set_correlation_id(value: str) -> None:
    """Make ``value`` the correlation ID of the current async task."""
    _correlation_id.set(value)


def get_correlation_id() -> str | None:
    """Return the correlation ID of the current async task, or ``None`` outside a request."""
    return _correlation_id.get()
