"""The gateway's game routes, with a fake game service and a real Redis started in Docker.

The fake game service lives in memory: every request the gateway would send over the network is
handed to a function here instead. That lets a test decide what "the game service" answers and
check exactly what the gateway sent it.
"""

import json
from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from gateway.app import create_app
from gateway.routes import MAX_BODY_BYTES
from gateway.settings import GatewaySettings

pytestmark = pytest.mark.integration

SESSION = "2f1c9f0e-58a4-4a53-9d0c-6f1e0d6f2a11"
TOKEN = {"Authorization": "Bearer secret-token"}
GAME_VIEW = {"session_id": SESSION, "status": "in_progress", "round": 1}


class FakeGame:
    """Stands in for the game service: remembers each request and gives a prepared answer."""

    def __init__(self) -> None:
        """Start with a plain 200 answer."""
        self.requests: list[httpx2.Request] = []
        self.answer: Callable[[httpx2.Request], httpx2.Response] = lambda _request: httpx2.Response(
            200, json=GAME_VIEW
        )

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        """Handle one request the gateway sent."""
        self.requests.append(request)
        return self.answer(request)

    def answers(self, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
        """Answer every following request with this status and JSON body."""
        self.answer = lambda _request: httpx2.Response(status, json=body, headers=headers)

    @property
    def last(self) -> httpx2.Request:
        """The most recent request."""
        return self.requests[-1]


@pytest.fixture
def game() -> FakeGame:
    """A fake game service for one test."""
    return FakeGame()


@pytest.fixture
def make_api(
    redis_url: str, make_settings: Callable[..., GatewaySettings], game: FakeGame
) -> Iterator[Callable[..., TestClient]]:
    """Give a test a function that builds the app in front of the fake game service.

    The per-client limit is set far out of reach, so only the tests about limits meet one.
    """
    clients: list[TestClient] = []

    def build(**settings: Any) -> TestClient:
        """Build and start the app with the given settings."""
        resolved = make_settings(redis_url, **({"per_minute": 60_000, "burst": 1_000} | settings))
        client = TestClient(create_app(resolved, game_transport=httpx2.MockTransport(game)))
        client.__enter__()
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def api(make_api: Callable[..., TestClient]) -> TestClient:
    """The app with default settings."""
    return make_api()


def error_code(response: Any) -> str:
    """Return the machine-readable code of an error response."""
    code: str = response.json()["error"]["code"]
    return code


# --- Every route reaches the right place -------------------------------------------------------

ROUTES = [
    ("POST", "/sessions", None),
    ("GET", f"/sessions/{SESSION}", None),
    ("POST", f"/sessions/{SESSION}/actions", {"action_id": "travel"}),
    ("POST", f"/sessions/{SESSION}/questions", {"question": "How are you sleeping?"}),
    ("POST", f"/sessions/{SESSION}/diagnosis", {"diagnosis_id": "giardia-duodenalis"}),
    ("POST", f"/sessions/{SESSION}/treatment", {"treatment_id": "metronidazole"}),
    ("GET", "/diagnoses?q=gia", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=[r[1] for r in ROUTES])
def test_a_route_is_handed_to_the_game_service_and_its_answer_handed_back(
    api: TestClient, game: FakeGame, method: str, path: str, body: dict[str, str] | None
) -> None:
    """Same method, same path without the /api/v1 prefix, same body; the answer comes back as is."""
    response = api.request(method, f"/api/v1{path}", json=body, headers=TOKEN)

    assert response.status_code == 200
    assert response.json() == GAME_VIEW
    assert len(game.requests) == 1
    assert game.last.method == method
    assert str(game.last.url) == f"http://game.test{path}"
    assert (json.loads(game.last.content) if game.last.content else None) == body


def test_the_token_and_the_idempotency_key_travel_along(api: TestClient, game: FakeGame) -> None:
    """The game service checks the token and the key, so it must receive them untouched."""
    headers = TOKEN | {"Idempotency-Key": "retry-key-0001"}

    api.post(f"/api/v1/sessions/{SESSION}/actions", json={"action_id": "travel"}, headers=headers)

    assert game.last.headers["authorization"] == "Bearer secret-token"
    assert game.last.headers["idempotency-key"] == "retry-key-0001"
    assert game.last.headers["content-type"] == "application/json"


def test_other_client_headers_stop_at_the_gateway(api: TestClient, game: FakeGame) -> None:
    """Cookies and forwarding headers are the browser's business, not the game service's."""
    headers = TOKEN | {"Cookie": "tracking=1", "X-Forwarded-For": "10.0.0.1", "X-Admin": "true"}

    api.get(f"/api/v1/sessions/{SESSION}", headers=headers)

    assert [
        name for name in ("cookie", "x-forwarded-for", "x-admin") if name in game.last.headers
    ] == []


def test_both_services_see_the_same_correlation_id(api: TestClient, game: FakeGame) -> None:
    """One ID follows the request through both services, and comes back to the caller."""
    response = api.get(f"/api/v1/sessions/{SESSION}", headers=TOKEN)

    assert game.last.headers["x-correlation-id"] == response.headers["X-Correlation-ID"]


def test_a_callers_correlation_id_is_kept(api: TestClient, game: FakeGame) -> None:
    """An ID the caller sent is used for the whole chain."""
    sent = str(uuid4())

    api.get(f"/api/v1/sessions/{SESSION}", headers=TOKEN | {"X-Correlation-ID": sent})

    assert game.last.headers["x-correlation-id"] == sent


def test_starting_a_game_returns_the_game_services_201(api: TestClient, game: FakeGame) -> None:
    """The status is the game service's, not a fixed one."""
    game.answers(201, {"token": "t", "session": GAME_VIEW})

    response = api.post("/api/v1/sessions")

    assert response.status_code == 201
    assert response.json() == {"token": "t", "session": GAME_VIEW}


def test_a_body_sent_with_start_is_not_passed_on(api: TestClient, game: FakeGame) -> None:
    """Starting a game takes no input, so none is forwarded."""
    api.post("/api/v1/sessions", json={"case_slug": "safari-fever"})

    assert game.last.content == b""


# --- The game service's errors are the player's answers ----------------------------------------


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "unauthorized"),
        (404, "not_found"),
        (409, "rule_violation"),
        (422, "unknown_choice"),
        (429, "budget_exhausted"),
        (503, "llm_unavailable"),
    ],
)
def test_an_error_from_the_game_service_passes_through_unchanged(
    api: TestClient, game: FakeGame, status: int, code: str
) -> None:
    """The gateway does not rewrite what the game service says went wrong."""
    body = {"error": {"code": code, "message": "Explained by the game.", "correlation_id": "x"}}
    game.answers(status, body)

    response = api.post(
        f"/api/v1/sessions/{SESSION}/actions", json={"action_id": "travel"}, headers=TOKEN
    )

    assert response.status_code == status
    assert response.json() == body


def test_the_game_services_retry_and_auth_hints_pass_through(
    api: TestClient, game: FakeGame
) -> None:
    """``WWW-Authenticate`` and ``Retry-After`` come back; other upstream headers do not."""
    game.answers(
        401, {"error": {"code": "unauthorized"}}, {"WWW-Authenticate": "Bearer", "Server": "x"}
    )

    response = api.get(f"/api/v1/sessions/{SESSION}")

    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.headers.get("Server") != "x"


def test_a_validation_error_of_the_game_service_is_not_repeated_in_the_gateway(
    api: TestClient, game: FakeGame
) -> None:
    """The gateway passes any JSON body on. Whether it is a valid move is the game's call."""
    api.post(f"/api/v1/sessions/{SESSION}/actions", json={"nonsense": True}, headers=TOKEN)

    assert json.loads(game.last.content) == {"nonsense": True}


# --- What the gateway refuses on its own -------------------------------------------------------


def test_a_session_id_that_is_not_a_uuid_is_refused(api: TestClient, game: FakeGame) -> None:
    """A malformed id never reaches the game service."""
    response = api.get("/api/v1/sessions/not-a-uuid", headers=TOKEN)

    assert response.status_code == 422
    assert error_code(response) == "validation_error"
    assert game.requests == []


def test_a_body_declared_too_large_is_refused(api: TestClient, game: FakeGame) -> None:
    """An oversized body is refused from its Content-Length, before it is read."""
    response = api.post(
        f"/api/v1/sessions/{SESSION}/questions",
        json={"question": "x" * MAX_BODY_BYTES},
        headers=TOKEN,
    )

    assert response.status_code == 413
    assert error_code(response) == "payload_too_large"
    assert game.requests == []


def test_a_body_streamed_without_a_length_is_cut_off_at_the_limit(
    api: TestClient, game: FakeGame
) -> None:
    """A body sent in pieces, with no declared length, is counted as it arrives."""

    def pieces() -> Iterator[bytes]:
        """Send more than the limit in small chunks."""
        for _ in range(MAX_BODY_BYTES // 512 + 2):
            yield b"x" * 512

    response = api.post(f"/api/v1/sessions/{SESSION}/questions", content=pieces(), headers=TOKEN)

    assert response.status_code == 413
    assert game.requests == []


def test_a_body_of_exactly_the_limit_is_passed_on(api: TestClient, game: FakeGame) -> None:
    """The size limit is inclusive."""
    response = api.post(
        f"/api/v1/sessions/{SESSION}/actions", content=b"x" * MAX_BODY_BYTES, headers=TOKEN
    )

    assert response.status_code == 200
    assert len(game.last.content) == MAX_BODY_BYTES


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/readyz"),
        ("GET", "/api/v1/sessions"),
        ("DELETE", f"/api/v1/sessions/{SESSION}"),
        ("POST", f"/api/v1/sessions/{SESSION}/secret"),
        ("GET", "/api/v1/docs"),
    ],
)
def test_only_the_listed_routes_exist(
    api: TestClient, game: FakeGame, method: str, path: str
) -> None:
    """The gateway is a list of routes, not an open door to everything on the game service."""
    response = api.request(method, path, headers=TOKEN)

    assert response.status_code in (404, 405)
    assert game.requests == []


# --- When the game service is in trouble -------------------------------------------------------


def test_an_unreachable_game_service_is_503(api: TestClient, game: FakeGame) -> None:
    """A refused connection is reported as a dependency that is down, in the usual error shape."""

    def refuse(request: httpx2.Request) -> httpx2.Response:
        """Fail the way a closed port does."""
        raise httpx2.ConnectError("connection refused", request=request)

    game.answer = refuse

    response = api.get(f"/api/v1/sessions/{SESSION}", headers=TOKEN)

    assert response.status_code == 503
    assert error_code(response) == "dependency_unavailable"
    assert response.json()["error"]["correlation_id"] == response.headers["X-Correlation-ID"]


def test_a_game_service_that_does_not_answer_in_time_is_504(
    api: TestClient, game: FakeGame
) -> None:
    """A timeout gets its own status: the move may still have been played, so retry with the key."""

    def too_slow(request: httpx2.Request) -> httpx2.Response:
        """Fail the way a slow answer does."""
        raise httpx2.ReadTimeout("timed out", request=request)

    game.answer = too_slow

    response = api.post(
        f"/api/v1/sessions/{SESSION}/actions", json={"action_id": "travel"}, headers=TOKEN
    )

    assert response.status_code == 504
    assert error_code(response) == "upstream_timeout"


def test_an_answer_that_is_not_json_is_502_and_not_shown(api: TestClient, game: FakeGame) -> None:
    """An HTML error page from somewhere in between is not handed to the browser."""
    game.answer = lambda _request: httpx2.Response(500, text="<html>secret stack trace</html>")

    response = api.get(f"/api/v1/sessions/{SESSION}", headers=TOKEN)

    assert response.status_code == 502
    assert error_code(response) == "bad_gateway"
    assert "secret" not in response.text


def test_ping_and_health_do_not_need_the_game_service(api: TestClient, game: FakeGame) -> None:
    """The gateway's own routes answer whatever state the game service is in."""
    assert api.get("/api/v1/ping").json() == {"message": "pong"}
    assert api.get("/readyz").status_code == 200
    assert game.requests == []


# --- The limit on typed questions --------------------------------------------------------------


def ask(api: TestClient, session: str) -> Any:
    """Type one question in a game session."""
    return api.post(
        f"/api/v1/sessions/{session}/questions", json={"question": "Any fever?"}, headers=TOKEN
    )


def test_questions_past_the_sessions_limit_are_refused(
    make_api: Callable[..., TestClient], game: FakeGame
) -> None:
    """Two back to back are served; the third gets 429, a wait hint, and never reaches a model."""
    api = make_api(questions_per_minute=6, question_burst=2)
    session = str(uuid4())

    served = [ask(api, session).status_code for _ in range(2)]
    refused = ask(api, session)

    assert served == [200, 200]
    assert refused.status_code == 429
    assert error_code(refused) == "question_rate_limited"
    # Six a minute is one every ten seconds.
    assert 1 <= int(refused.headers["Retry-After"]) <= 10
    assert len(game.requests) == 2


def test_cards_still_work_when_questions_are_used_up(
    make_api: Callable[..., TestClient], game: FakeGame
) -> None:
    """The question limit is only about questions."""
    api = make_api(question_burst=1)
    session = str(uuid4())
    ask(api, session)
    assert ask(api, session).status_code == 429

    played = api.post(
        f"/api/v1/sessions/{session}/actions", json={"action_id": "travel"}, headers=TOKEN
    )
    fetched = api.get(f"/api/v1/sessions/{session}", headers=TOKEN)

    assert (played.status_code, fetched.status_code) == (200, 200)


def test_each_game_session_has_its_own_question_limit(
    make_api: Callable[..., TestClient], game: FakeGame
) -> None:
    """One talkative game does not silence another."""
    api = make_api(question_burst=1)
    chatty, quiet = str(uuid4()), str(uuid4())
    ask(api, chatty)

    assert ask(api, chatty).status_code == 429
    assert ask(api, quiet).status_code == 200


def test_the_client_limit_applies_to_game_routes_too(
    make_api: Callable[..., TestClient], game: FakeGame, redis_url: str
) -> None:
    """Game routes sit behind the same per-client bucket as every API route."""
    api = make_api(per_minute=1, burst=1)
    statuses = {api.get(f"/api/v1/sessions/{SESSION}", headers=TOKEN).status_code for _ in range(5)}

    assert 429 in statuses
    assert len(game.requests) <= 1
