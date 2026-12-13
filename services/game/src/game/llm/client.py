"""Calls language models through OpenRouter's chat completions API.

This is a small hand-written client on top of ``httpx2``: one request shape, one response shape,
both spelled out below. Nothing is retried here. Callers decide what a failure means, because a
retry costs money and time.

Every failure leaves as ``BoundaryError`` with the LLM boundary: a timeout, a network error, an
error status, or an answer that does not have the expected shape.
"""

import json
import time
from typing import Any, Protocol

import httpx2
from infestigator_common import Boundary, BoundaryError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

Message = dict[str, Any]
"""One chat message in the API's format: ``{"role": "user", "content": "..."}``."""

Tool = dict[str, Any]
"""One tool definition in the API's format: a name, a description and a JSON Schema."""


ERROR_EXCERPT_LENGTH = 300
"""How much of an error answer is kept in the error message, and so in the logs."""


class OpenRouterError(Exception):
    """OpenRouter answered with an error: an error status, or an error inside a 200 answer.

    The message carries the status and the start of the answer, which says why (no credit, the
    model is overloaded, a setting the model does not accept). The request, and with it the API
    key, is never part of the message.
    """


class _Lenient(BaseModel):
    """Base for parsed API responses: unknown fields are ignored, since the API may add some."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class _FunctionCall(_Lenient):
    """The function part of a tool call, as the API sends it."""

    name: str
    arguments: str


class _ToolCall(_Lenient):
    """A tool call, as the API sends it."""

    id: str
    function: _FunctionCall


class _Message(_Lenient):
    """The assistant's message, as the API sends it."""

    content: str | None = None
    tool_calls: tuple[_ToolCall, ...] | None = None


class _Choice(_Lenient):
    """One completion. We always ask for one."""

    message: _Message
    finish_reason: str | None = None


class _Usage(_Lenient):
    """Token counts and, when OpenRouter reports it, the price of the call in dollars."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: float | None = None


class _Completion(_Lenient):
    """The whole response body."""

    choices: tuple[_Choice, ...] = Field(min_length=1)
    usage: _Usage = _Usage()


class ToolCall(BaseModel):
    """A request by the model to run one of our tools.

    Attributes:
        id: The API's identifier of the call. The tool result must quote it.
        name: Which tool.
        arguments: The arguments as a JSON string, exactly as the model wrote them. They are
            not trusted: the caller validates them.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    arguments: str


class LlmReply(BaseModel):
    """What a model answered, with what the call cost.

    Attributes:
        content: The text of the answer, if any.
        tool_calls: The tools the model wants run, if any.
        prompt_tokens: Tokens we sent.
        completion_tokens: Tokens the model wrote.
        cost_usd: Price of the call in dollars, or ``None`` when the API did not report it.
        latency_ms: How long the call took.
        truncated: ``True`` when the model ran into ``max_tokens`` before it was done. The
            text is then cut off mid-sentence, or empty when the model spent the whole
            allowance on thinking.
    """

    model_config = ConfigDict(frozen=True)

    content: str | None
    tool_calls: tuple[ToolCall, ...]
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None
    latency_ms: float
    truncated: bool = False

    def as_message(self) -> Message:
        """Return this reply as a chat message.

        It is appended to the conversation before the results of its tool calls.
        """
        message: Message = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            message["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in self.tool_calls
            ]
        return message


class LlmClient(Protocol):
    """Anything that can complete a chat. The real client below, or a scripted one in tests."""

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
        """Send a conversation to a model and return its reply.

        Args:
            model: OpenRouter model identifier.
            messages: The conversation so far.
            max_tokens: Longest reply allowed, thinking included.
            temperature: 0 is the most predictable.
            tools: Tools the model may call, if any.
            reasoning_effort: How much the model may think before answering: ``none``,
                ``minimal``, ``low``, ``medium`` or ``high``. ``None`` leaves it to the
                model's own default.
        """
        ...


class OpenRouterClient:
    """The real client. Sends requests to OpenRouter."""

    def __init__(self, http: httpx2.AsyncClient, api_key: str, base_url: str) -> None:
        """Keep the HTTP client (which carries the timeout), the key and the API's address."""
        self._http = http
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}/chat/completions"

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
        """Send a conversation to a model and return its reply.

        Raises:
            BoundaryError: The call timed out or failed, the API answered with an error, or the
                answer does not have the expected shape.
        """
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            # Ask OpenRouter to report the price of the call along with the token counts.
            "usage": {"include": True},
        }
        if tools:
            body["tools"] = tools
        if reasoning_effort is not None:
            body["reasoning"] = {"effort": reasoning_effort}
        started = time.perf_counter()
        try:
            response = await self._http.post(
                self._url, json=body, headers={"Authorization": f"Bearer {self._api_key}"}
            )
            if response.is_error:
                raise OpenRouterError(
                    f"status {response.status_code}: {response.text[:ERROR_EXCERPT_LENGTH]}"
                )
            payload = response.json()
            if isinstance(payload, dict) and "error" in payload:
                # OpenRouter can report a provider's failure inside a 200 response.
                raise OpenRouterError(
                    f"status 200: {json.dumps(payload['error'])[:ERROR_EXCERPT_LENGTH]}"
                )
            completion = _Completion.model_validate(payload)
        except (httpx2.HTTPError, OpenRouterError, ValidationError, ValueError) as exc:
            raise BoundaryError(Boundary.LLM, "OpenRouterClient.complete", exc) from exc

        message = completion.choices[0].message
        return LlmReply(
            content=message.content,
            tool_calls=tuple(
                ToolCall(id=call.id, name=call.function.name, arguments=call.function.arguments)
                for call in message.tool_calls or ()
            ),
            prompt_tokens=completion.usage.prompt_tokens,
            completion_tokens=completion.usage.completion_tokens,
            cost_usd=completion.usage.cost,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            truncated=completion.choices[0].finish_reason == "length",
        )
