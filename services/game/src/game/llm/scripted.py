"""A stand-in language model that answers from a script. For tests and dry runs.

The agents only know the ``LlmClient`` protocol, so anything with a matching ``complete`` method
can take the real client's place. This one returns prepared replies in order and remembers every
request, which lets a test say "the model answers this, then that" and afterwards check exactly
what was sent to it.
"""

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from infestigator_common import Boundary, BoundaryError

from game.llm.client import LlmReply, Message, Tool, ToolCall

PROMPT_TOKENS = 100
"""Tokens every scripted reply reports as sent."""

COMPLETION_TOKENS = 20
"""Tokens every scripted reply reports as written."""


def text_reply(text: str | None) -> LlmReply:
    """Build a reply in which the model wrote text and called no tool."""
    return _reply(text, ())


def cut_off_reply(text: str | None) -> LlmReply:
    """Build a reply that ran into the token limit: cut-off text, or none at all."""
    return _reply(text, (), truncated=True)


def tool_reply(*calls: tuple[str, dict[str, Any] | str]) -> LlmReply:
    """Build a reply in which the model called tools.

    Args:
        calls: One ``(tool name, arguments)`` pair per call. Arguments given as a dict are
            written as JSON; a string is passed on as it is, to script malformed arguments.
    """
    return _reply(
        None,
        tuple(
            ToolCall(
                id=f"call_{index}",
                name=name,
                arguments=arguments if isinstance(arguments, str) else json.dumps(arguments),
            )
            for index, (name, arguments) in enumerate(calls)
        ),
    )


@dataclass(frozen=True, slots=True)
class Slow:
    """A scripted step that takes time: the reply arrives only after ``seconds``."""

    reply: LlmReply
    seconds: float


def failure(message: str = "scripted failure") -> BoundaryError:
    """Build the error the real client raises when a model call fails."""
    return BoundaryError(Boundary.LLM, "ScriptedLlm.complete", message)


class ScriptedLlm:
    """Answers model calls from a prepared list, in order.

    Attributes:
        requests: Every call made so far, as the keyword arguments it was made with.
    """

    def __init__(self, *steps: LlmReply | BoundaryError | Slow) -> None:
        """Keep the script: each step is a reply to return, an error to raise or a slow reply."""
        self._steps = list(steps)
        self.requests: list[dict[str, Any]] = []

    async def complete(
        self,
        *,
        model: str,
        messages: list[Message],
        max_tokens: int,
        temperature: float,
        tools: list[Tool] | None = None,
        reasoning_effort: str | None = None,
    ) -> LlmReply:
        """Return the next scripted reply, or raise the next scripted error.

        Raises:
            AssertionError: The script has run out: the code under test made a call the test
                did not expect.
            BoundaryError: The next step of the script is an error.
        """
        self.requests.append(
            {
                "model": model,
                # A copy: the caller may go on appending to its own list.
                "messages": list(messages),
                "max_tokens": max_tokens,
                "temperature": temperature,
                "tools": tools,
                "reasoning_effort": reasoning_effort,
            }
        )
        if not self._steps:
            raise AssertionError("the model was called more often than the script allows")
        step = self._steps.pop(0)
        if isinstance(step, BoundaryError):
            raise step
        if isinstance(step, Slow):
            await asyncio.sleep(step.seconds)
            return step.reply
        return step

    @property
    def sent_text(self) -> str:
        """Everything sent to the model so far, as one string. Handy for "never sent" checks."""
        return json.dumps(self.requests, default=str)


def _reply(
    content: str | None, tool_calls: tuple[ToolCall, ...], *, truncated: bool = False
) -> LlmReply:
    """Build a reply with fixed token counts, price and latency."""
    return LlmReply(
        content=content,
        tool_calls=tool_calls,
        prompt_tokens=PROMPT_TOKENS,
        completion_tokens=COMPLETION_TOKENS,
        cost_usd=0.00002,
        latency_ms=1.0,
        truncated=truncated,
    )
