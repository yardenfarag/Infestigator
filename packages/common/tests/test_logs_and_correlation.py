"""Tests for JSON logging and correlation IDs."""

import asyncio
import io
import json
import logging
from collections.abc import Iterator

import pytest
import structlog
from infestigator_common import (
    configure_logging,
    get_correlation_id,
    is_valid_correlation_id,
    new_correlation_id,
    set_correlation_id,
)


@pytest.fixture
def log_output() -> Iterator[io.StringIO]:
    """Configure JSON logging for one test and return what it writes.

    The real setup writes to stdout. Here its handler is pointed at an in-memory buffer instead,
    so the test reads exactly what was logged without depending on how pytest captures stdout.
    Afterwards the logging setup is put back as it was.
    """
    root = logging.getLogger()
    previous_handlers, previous_level = list(root.handlers), root.level
    configure_logging("test-service", "INFO")
    buffer = io.StringIO()
    (handler,) = root.handlers
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)
    yield buffer
    root.handlers, root.level = previous_handlers, previous_level
    structlog.reset_defaults()


def last_log_line(log_output: io.StringIO) -> dict[str, object]:
    """Parse the most recent log line as JSON."""
    line = log_output.getvalue().strip().splitlines()[-1]
    parsed: dict[str, object] = json.loads(line)
    return parsed


def test_structlog_line_is_json_with_service_and_correlation_id(log_output: io.StringIO) -> None:
    """Our own log calls come out as one JSON object with the standard fields."""

    async def handle_request() -> None:
        """Log from inside a task that has a correlation ID."""
        set_correlation_id("request-12345678")
        structlog.get_logger("test").info("lab_order_published", order_id="ORD-123")

    asyncio.run(handle_request())

    line = last_log_line(log_output)
    assert line["event"] == "lab_order_published"
    assert line["order_id"] == "ORD-123"
    assert line["service"] == "test-service"
    assert line["correlation_id"] == "request-12345678"
    assert line["level"] == "info"
    assert "timestamp" in line


def test_library_logs_come_out_in_the_same_json_shape(log_output: io.StringIO) -> None:
    """Lines from Python's built-in logging (used by libraries) get the same JSON treatment."""
    logging.getLogger("uvicorn.error").warning("something from a library")

    line = last_log_line(log_output)
    assert line["event"] == "something from a library"
    assert line["service"] == "test-service"
    assert line["level"] == "warning"


def test_levels_below_the_configured_one_are_dropped(log_output: io.StringIO) -> None:
    """A DEBUG line is not written when the level is INFO, and an INFO line is."""
    structlog.get_logger("test").debug("too_chatty")
    assert log_output.getvalue() == ""

    structlog.get_logger("test").info("just_right")
    assert last_log_line(log_output)["event"] == "just_right"


def test_correlation_ids_do_not_leak_between_concurrent_tasks() -> None:
    """Two requests handled at the same time each keep their own correlation ID."""

    async def handle(correlation_id: str) -> str | None:
        """Set an ID, give other tasks a chance to run, then read it back."""
        set_correlation_id(correlation_id)
        await asyncio.sleep(0.01)
        return get_correlation_id()

    async def run_both() -> list[str | None]:
        """Run two handlers concurrently."""
        return await asyncio.gather(handle("request-aaaaaaaa"), handle("request-bbbbbbbb"))

    assert asyncio.run(run_both()) == ["request-aaaaaaaa", "request-bbbbbbbb"]


def test_new_correlation_ids_are_valid_and_unique() -> None:
    """Generated IDs pass our own validity check and do not repeat."""
    first, second = new_correlation_id(), new_correlation_id()

    assert is_valid_correlation_id(first)
    assert first != second


@pytest.mark.parametrize(
    "value", ["short", "", "has space in it", "line\nbreak-in-it", "x" * 65, "emoji-🪱-inside"]
)
def test_suspicious_correlation_ids_are_invalid(value: str) -> None:
    """Values that could forge or flood log lines are not accepted from callers."""
    assert not is_valid_correlation_id(value)
