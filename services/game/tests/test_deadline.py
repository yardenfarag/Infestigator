"""The shared time limit for the model calls of one card or question."""

import asyncio
import time

import pytest
from game.agents.deadline import Deadline, complete_within
from game.llm import LlmReply
from game.llm.scripted import ScriptedLlm, Slow, failure, text_reply
from infestigator_common import Boundary, BoundaryError

REQUEST = {"model": "test/model", "messages": [], "max_tokens": 10, "temperature": 0.0}


def call(llm: ScriptedLlm, deadline: Deadline) -> LlmReply:
    """Make one model call under a deadline."""
    return asyncio.run(complete_within(llm, deadline, **REQUEST))


def test_a_new_deadline_has_its_time_left() -> None:
    """The clock starts when the deadline is made."""
    deadline = Deadline(5.0)

    assert 4.5 < deadline.remaining <= 5.0
    assert not deadline.expired


def test_a_passed_deadline_has_nothing_left() -> None:
    """Time left never goes below zero."""
    deadline = Deadline(0.01)
    time.sleep(0.03)

    assert deadline.remaining == 0.0
    assert deadline.expired


def test_a_call_in_time_returns_the_reply() -> None:
    """Within the deadline, the call behaves as if there were none."""
    llm = ScriptedLlm(text_reply("hello"))

    assert call(llm, Deadline(5.0)).content == "hello"
    assert llm.requests[0]["model"] == "test/model"


def test_a_call_that_takes_too_long_is_stopped() -> None:
    """A slow call is cancelled when the time is up, and reported like any failed model call."""
    llm = ScriptedLlm(Slow(text_reply("too late"), seconds=5.0))
    started = time.monotonic()

    with pytest.raises(BoundaryError) as raised:
        call(llm, Deadline(0.05))

    assert time.monotonic() - started < 1.0
    assert raised.value.boundary is Boundary.LLM
    assert raised.value.error_name == "TimeoutError"


def test_no_call_is_started_after_the_deadline() -> None:
    """With no time left the model is not called at all: nothing to pay for, nothing to wait on."""
    llm = ScriptedLlm(text_reply("never asked for"))
    deadline = Deadline(0.0)

    with pytest.raises(BoundaryError):
        call(llm, deadline)

    assert llm.requests == []


def test_a_failed_call_is_still_a_failed_call() -> None:
    """The deadline does not hide other failures."""
    llm = ScriptedLlm(failure("no credit"))

    with pytest.raises(BoundaryError, match="no credit"):
        call(llm, Deadline(5.0))
