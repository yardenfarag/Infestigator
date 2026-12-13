"""The OpenRouter client against a fake HTTP server. No request leaves the machine."""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from game.llm import LlmReply, OpenRouterClient
from infestigator_common import Boundary, BoundaryError

Handler = Callable[[httpx2.Request], httpx2.Response]

ANSWER: dict[str, Any] = {
    "id": "gen-1",
    "choices": [{"message": {"role": "assistant", "content": "Hello, doc."}}],
    "usage": {"prompt_tokens": 42, "completion_tokens": 7, "cost": 0.0000077},
}


def complete(handler: Handler, **overrides: Any) -> LlmReply:
    """Send one completion request to a fake server that answers with ``handler``."""

    async def run() -> LlmReply:
        """Open a client on the fake transport, make the call, close the client."""
        # MockTransport hands every request to a function instead of the network.
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler), timeout=5) as http:
            client = OpenRouterClient(http, "test-key", "https://llm.test/api/v1/")
            arguments: dict[str, Any] = {
                "model": "vendor/model",
                "messages": [{"role": "user", "content": "Hi"}],
                "max_tokens": 50,
                "temperature": 0.5,
            } | overrides
            return await client.complete(**arguments)

    return asyncio.run(run())


def answering(body: Any, status: int = 200) -> Handler:
    """Build a fake server that always gives the same JSON answer."""
    return lambda _request: httpx2.Response(status, json=body)


def test_a_text_answer_is_parsed() -> None:
    """Text, token counts and price are read from the answer; latency is measured."""
    reply = complete(answering(ANSWER))

    assert reply.content == "Hello, doc."
    assert reply.tool_calls == ()
    assert (reply.prompt_tokens, reply.completion_tokens) == (42, 7)
    assert reply.cost_usd == pytest.approx(0.0000077)
    assert reply.latency_ms >= 0


def test_tool_calls_are_parsed() -> None:
    """Tool calls arrive with their id, name and raw argument string."""
    message = {
        "content": None,
        "tool_calls": [
            {
                "id": "call_a",
                "type": "function",
                "function": {"name": "get_patient_fact", "arguments": '{"topic": "travel"}'},
            }
        ],
    }

    reply = complete(answering(ANSWER | {"choices": [{"message": message}]}))

    assert reply.content is None
    assert [(c.id, c.name, c.arguments) for c in reply.tool_calls] == [
        ("call_a", "get_patient_fact", '{"topic": "travel"}')
    ]


def test_an_answer_without_usage_counts_as_zero_tokens_and_unknown_price() -> None:
    """Some providers leave usage out. That is not a reason to lose the answer."""
    reply = complete(answering({"choices": ANSWER["choices"]}))

    assert (reply.prompt_tokens, reply.completion_tokens, reply.cost_usd) == (0, 0, None)


def test_the_request_has_the_expected_shape() -> None:
    """One POST to /chat/completions with the key, the model settings and a request for cost."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        """Remember the request and answer normally."""
        seen.append(request)
        return httpx2.Response(200, json=ANSWER)

    complete(handler)

    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://llm.test/api/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert json.loads(request.content) == {
        "model": "vendor/model",
        "messages": [{"role": "user", "content": "Hi"}],
        "max_tokens": 50,
        "temperature": 0.5,
        "usage": {"include": True},
    }


def test_tools_are_sent_only_when_given() -> None:
    """The tool list goes into the request body as it is."""
    seen: list[Any] = []
    tool = {"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}

    def handler(request: httpx2.Request) -> httpx2.Response:
        """Remember the request body and answer normally."""
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json=ANSWER)

    complete(handler, tools=[tool])

    assert seen[0]["tools"] == [tool]


def test_reasoning_effort_is_sent_only_when_given() -> None:
    """``reasoning_effort="none"`` asks OpenRouter to switch the model's thinking off."""
    seen: list[Any] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        """Remember the request body and answer normally."""
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json=ANSWER)

    complete(handler, reasoning_effort="none")
    complete(handler)

    assert seen[0]["reasoning"] == {"effort": "none"}
    assert "reasoning" not in seen[1]


@pytest.mark.parametrize(
    ("finish_reason", "truncated"),
    [("length", True), ("stop", False), ("tool_calls", False), (None, False)],
)
def test_a_reply_that_hit_the_token_limit_is_marked(
    finish_reason: str | None, truncated: bool
) -> None:
    """``finish_reason: length`` means the model was cut off before it was done."""
    choice = {"message": {"content": "I work from home, and I"}, "finish_reason": finish_reason}

    reply = complete(answering(ANSWER | {"choices": [choice]}))

    assert reply.truncated is truncated


def test_a_reply_becomes_an_assistant_message_with_its_tool_calls() -> None:
    """``as_message`` writes the reply in the API's own format, to send back in the next step."""
    message = {
        "content": None,
        "tool_calls": [{"id": "call_a", "function": {"name": "t", "arguments": "{}"}}],
    }
    reply = complete(answering(ANSWER | {"choices": [{"message": message}]}))

    assert reply.as_message() == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "call_a", "type": "function", "function": {"name": "t", "arguments": "{}"}}
        ],
    }
    assert complete(answering(ANSWER)).as_message() == {
        "role": "assistant",
        "content": "Hello, doc.",
    }


def raising_timeout(request: httpx2.Request) -> httpx2.Response:
    """A fake server that never answers in time."""
    raise httpx2.ReadTimeout("too slow", request=request)


@pytest.mark.parametrize(
    ("handler", "error_name"),
    [
        (answering({"error": {"message": "no credit"}}, status=402), "OpenRouterError"),
        (answering({"error": {"message": "overloaded"}}, status=503), "OpenRouterError"),
        (answering({"error": {"message": "provider failed", "code": 502}}), "OpenRouterError"),
        (answering({"choices": []}), "ValidationError"),
        (answering({"unexpected": True}), "ValidationError"),
        (answering(["not", "an", "object"]), "ValidationError"),
        (lambda _request: httpx2.Response(200, text="<html>oops</html>"), "JSONDecodeError"),
        (raising_timeout, "ReadTimeout"),
    ],
    ids=[
        "402",
        "503",
        "error-in-200",
        "no-choices",
        "wrong-shape",
        "not-an-object",
        "not-json",
        "timeout",
    ],
)
def test_every_failure_is_a_boundary_error(handler: Handler, error_name: str) -> None:
    """Error statuses, errors inside a 200, wrong shapes and timeouts all leave the same way."""
    with pytest.raises(BoundaryError) as raised:
        complete(handler)

    error = raised.value
    assert error.boundary is Boundary.LLM
    assert error.error_name == error_name
    assert error.function_name == "OpenRouterClient.complete"
    assert error.__cause__ is not None


def test_the_error_says_what_the_api_answered() -> None:
    """The status and the API's own reason are in the error, so the log line explains itself."""
    reason = {"error": {"message": "Reasoning is mandatory for this endpoint.", "code": 400}}

    with pytest.raises(BoundaryError) as raised:
        complete(answering(reason, status=400))

    assert "status 400" in raised.value.message
    assert "Reasoning is mandatory" in raised.value.message


def test_a_long_error_answer_is_cut_short() -> None:
    """A huge error page does not end up in the logs whole."""
    with pytest.raises(BoundaryError) as raised:
        complete(lambda _request: httpx2.Response(500, text="x" * 5000))

    assert len(raised.value.message) < 400


def test_the_api_key_is_not_in_the_error() -> None:
    """A failure that ends up in the logs must not carry the key with it."""
    with pytest.raises(BoundaryError) as raised:
        complete(answering({"error": "nope"}, status=401))

    assert "test-key" not in raised.value.formatted
