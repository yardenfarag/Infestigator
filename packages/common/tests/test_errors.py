"""Tests for BoundaryError formatting."""

import pytest
from infestigator_common import Boundary, BoundaryError


def test_format_has_four_parts_from_the_original_error() -> None:
    """The line reads: ErrorName || message || function_name || emoji."""
    error = BoundaryError(Boundary.CACHE, "check_redis", ConnectionError("connection refused"))

    assert str(error) == "ConnectionError || connection refused || check_redis || ⚡"
    assert error.formatted == str(error)


def test_plain_message_uses_boundary_error_as_the_name() -> None:
    """With no exception to wrap, the error names itself."""
    error = BoundaryError(Boundary.LLM, "ask_patient", "model returned no text")

    assert str(error) == "BoundaryError || model returned no text || ask_patient || 🤖"


def test_empty_message_falls_back_to_repr() -> None:
    """An exception with no message still produces something readable."""
    error = BoundaryError(Boundary.QUEUE, "publish", TimeoutError())

    assert str(error) == "TimeoutError || TimeoutError() || publish || 🐇"


def test_raise_from_keeps_the_original_error() -> None:
    """`raise ... from exc` attaches the original error as __cause__ for debugging."""
    original = ValueError("bad row")

    def save_move() -> None:
        """Fail the way a boundary function does: catch, wrap, re-raise."""
        try:
            raise original
        except ValueError as exc:
            raise BoundaryError(Boundary.DATABASE, "save_move", exc) from exc

    with pytest.raises(BoundaryError) as caught:
        save_move()

    assert caught.value.__cause__ is original
    assert caught.value.boundary is Boundary.DATABASE
    assert caught.value.function_name == "save_move"


def test_every_boundary_has_its_own_emoji() -> None:
    """No two boundaries share an emoji, or logs could not be told apart by eye."""
    emojis = [boundary.value for boundary in Boundary]

    assert len(set(emojis)) == len(emojis)
