"""One time limit for all the model calls made for a single card or typed question.

Each model call has its own timeout, but a typed question can need several calls in a row (up to
four routing steps and two patient tries). Without an overall limit the worst case is the sum of
all of them, far longer than a player, or the gateway in front of us, will wait.

A ``Deadline`` is created once per card or question and handed to every agent that works on it.
Each call then gets only the time that is left.
"""

import asyncio
import time
from typing import Any

from infestigator_common import Boundary, BoundaryError

from game.llm import LlmClient, LlmReply


class Deadline:
    """A point in time by which the work must be finished."""

    def __init__(self, seconds: float) -> None:
        """Start the clock: the deadline is ``seconds`` from now."""
        # monotonic(): a clock that only moves forward, unaffected by changes to the system time.
        self._ends_at = time.monotonic() + seconds

    @property
    def remaining(self) -> float:
        """Seconds left. Zero once the deadline has passed, never negative."""
        return max(0.0, self._ends_at - time.monotonic())

    @property
    def expired(self) -> bool:
        """Whether the deadline has passed."""
        return self.remaining <= 0


async def complete_within(llm: LlmClient, deadline: Deadline, **request: Any) -> LlmReply:
    """Make one model call, giving it only the time the deadline has left.

    Running out of time looks the same to the caller as any other failed model call, so the
    agents need no second error path: both fall back the way they already do.

    Args:
        llm: The model client.
        deadline: The limit shared by all calls for this card or question.
        request: The keyword arguments of ``LlmClient.complete``.

    Raises:
        BoundaryError: The call failed, or the deadline passed before or during it.
    """
    if deadline.expired:
        # No time left: do not start a call we would abandon at once and might still pay for.
        raise BoundaryError(Boundary.LLM, "complete_within", "the deadline has passed")
    try:
        # asyncio.timeout cancels the call when the time is up and raises TimeoutError here.
        async with asyncio.timeout(deadline.remaining):
            return await llm.complete(**request)
    except TimeoutError as exc:
        raise BoundaryError(Boundary.LLM, "complete_within", exc) from exc
