"""One error type for everything that goes wrong at the edge of our code.

A "boundary" is a place where our code talks to something it does not control: a database, a
queue, another service, an LLM. Failures there are expected in normal operation, so they all get
wrapped in one error type with one log format. That makes them easy to search for, count and alert
on, and keeps the original error attached for debugging.
"""

from enum import Enum


class Boundary(Enum):
    """The kinds of boundary, each with a fixed emoji so log lines can be scanned by eye."""

    HTTP = "🌐"
    DATABASE = "🐘"
    CACHE = "⚡"
    QUEUE = "🐇"
    STORAGE = "🪣"
    SEARCH = "🔎"
    WORKFLOW = "⏳"
    LLM = "🤖"
    ROUTE = "🚪"
    SCRIPT = "📜"


class BoundaryError(Exception):
    """A failure at a boundary, formatted as ``ErrorName || message || function_name || emoji``.

    Use it like this, so Python keeps the original error and its traceback as ``__cause__``::

        try:
            await redis.ping()
        except RedisError as exc:
            raise BoundaryError(Boundary.CACHE, "check_redis", exc) from exc

    Pure functions (scoring, parsing, mapping) do not use this. They raise ordinary exceptions and
    the boundary that called them does the wrapping.

    Attributes:
        boundary: Which kind of boundary failed.
        function_name: Name of our function in which the failure happened.
        error_name: Class name of the original error, or ``"BoundaryError"`` when there is none.
        message: The original error's message.
    """

    def __init__(self, boundary: Boundary, function_name: str, cause: BaseException | str) -> None:
        """Build the error from the original exception, or from a plain message.

        Args:
            boundary: Which kind of boundary failed.
            function_name: Name of our function in which the failure happened.
            cause: The original exception, or a message when there is no exception to wrap.
        """
        self.boundary = boundary
        self.function_name = function_name
        if isinstance(cause, BaseException):
            self.error_name = type(cause).__name__
            # Some exceptions have an empty message; repr() still says something useful then.
            self.message = str(cause) or repr(cause)
        else:
            self.error_name = type(self).__name__
            self.message = cause
        super().__init__(self.formatted)

    @property
    def formatted(self) -> str:
        """The error as one line in the standard format."""
        return (
            f"{self.error_name} || {self.message} || {self.function_name} || {self.boundary.value}"
        )
