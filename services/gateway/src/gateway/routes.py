"""The gateway's HTTP routes.

Three groups:

* Health routes, used by Docker and load balancers. They are never rate limited.
* Game routes under ``/api/v1``, used by the web app. Each one is handed to the game service and
  its answer is handed back unchanged. They are always rate limited.
* ``/api/v1/ping``, which answers without the game service.

What the gateway checks itself is what it can know without understanding games: the rate
limits, that a session id looks like one, and that a request body is small. What a valid move
is, and whether the token is right, is decided by the game service alone. Its request rules are
therefore written in one place and not copied here.
"""

import math
from http import HTTPStatus
from typing import Final
from uuid import UUID

import httpx2
import structlog
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from infestigator_common import Boundary, BoundaryError
from infestigator_common.web import error_response
from redis.asyncio import Redis
from redis.exceptions import RedisError

from gateway.game_client import GameClient
from gateway.rate_limit import TokenBucketLimiter

log = structlog.get_logger(__name__)

health_router = APIRouter(tags=["health"])
api_router = APIRouter(tags=["api"])

MAX_BODY_BYTES: Final = 4096
"""Largest request body the gateway passes on. The biggest real one, a typed question of 200
characters, is well under a kilobyte."""


class TooManyQuestionsError(Exception):
    """A player typed questions faster than one game session allows."""

    def __init__(self, retry_after_seconds: int) -> None:
        """Keep how long the player should wait."""
        super().__init__(f"retry after {retry_after_seconds} seconds")
        self.retry_after_seconds = retry_after_seconds


async def enforce_rate_limit(request: Request) -> None:
    """Refuse the request with 429 when the client's token bucket is empty.

    FastAPI runs this before every API route (it is attached as a "dependency" in ``app.py``).
    The client is identified by IP address.

    If Redis is down the limiter raises ``BoundaryError`` and the request fails with 503. That is
    a deliberate "fail closed" choice: without a working limiter we refuse traffic, because the
    limiter is what protects the paid LLM calls behind this API.

    Raises:
        HTTPException: With status 429 and a ``Retry-After`` header when the client must wait.
        BoundaryError: When Redis cannot be reached.
    """
    limiter: TokenBucketLimiter = request.app.state.rate_limiter
    client_key = request.client.host if request.client else "unknown"
    decision = await limiter.check(client_key)
    if not decision.allowed:
        retry_after = max(1, math.ceil(decision.retry_after_seconds))
        log.warning("rate_limited", client=client_key, retry_after_seconds=retry_after)
        raise HTTPException(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            detail="Too many requests. Please slow down.",
            headers={"Retry-After": str(retry_after)},
        )


async def enforce_question_limit(session_id: UUID, request: Request) -> None:
    """Refuse a typed question when this game session has asked too many too quickly.

    Typed questions are the only requests that cost money (they call language models), so they
    get a second, much smaller bucket per game session on top of the per-client one.

    Raises:
        TooManyQuestionsError: The session must wait before asking again.
        BoundaryError: When Redis cannot be reached.
    """
    limiter: TokenBucketLimiter = request.app.state.question_limiter
    decision = await limiter.check(f"question:{session_id}")
    if not decision.allowed:
        retry_after = max(1, math.ceil(decision.retry_after_seconds))
        log.warning(
            "question_rate_limited", session_id=str(session_id), retry_after_seconds=retry_after
        )
        raise TooManyQuestionsError(retry_after)


@health_router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: say the process is up. Checks nothing else, so it stays cheap and honest.

    If this fails, the container should be restarted.
    """
    return {"status": "ok"}


@health_router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    """Readiness: say whether the gateway can do useful work right now.

    It can only when Redis answers. If this fails, the container is fine but should receive no
    traffic until its dependency is back. Restarting it would not help.

    The game service is deliberately not checked here. If it is down, game routes answer 503
    one by one; taking the gateway out of service as well would only hide which part failed.
    """
    redis: Redis = request.app.state.redis
    try:
        await redis.ping()
    except (RedisError, OSError, TimeoutError) as exc:
        # Deliberately continuing after an error: report "not ready" and log why.
        log.warning("not_ready", error=BoundaryError(Boundary.CACHE, "readyz", exc).formatted)
        return JSONResponse(
            {"status": "not_ready", "checks": {"redis": "unreachable"}},
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
        )
    return JSONResponse({"status": "ready", "checks": {"redis": "ok"}})


@api_router.get("/ping")
async def ping() -> dict[str, str]:
    """Answer "pong" without calling the game service.

    It passes through the correlation ID, the rate limit and the error formatting, so it shows
    whether the gateway itself works when the game service does not.
    """
    return {"message": "pong"}


@api_router.post("/sessions", status_code=HTTPStatus.CREATED)
async def start_session(request: Request) -> Response:
    """Start a game. The answer holds the session and the token that controls it."""
    return await _forward(request, "/sessions", with_body=False)


@api_router.get("/sessions/{session_id}")
async def get_session(session_id: UUID, request: Request) -> Response:
    """Return the game as the player may see it right now. The web app polls this."""
    return await _forward(request, f"/sessions/{session_id}", with_body=False)


@api_router.post("/sessions/{session_id}/actions")
async def play_action(session_id: UUID, request: Request) -> Response:
    """Play an action card. Body: ``{"action_id": "..."}``."""
    return await _forward(request, f"/sessions/{session_id}/actions", with_body=True)


@api_router.post("/sessions/{session_id}/questions", dependencies=[Depends(enforce_question_limit)])
async def ask_question(session_id: UUID, request: Request) -> Response:
    """Ask the patient a typed question. Body: ``{"question": "..."}``.

    Limited per game session, because every question calls language models.
    """
    return await _forward(request, f"/sessions/{session_id}/questions", with_body=True)


@api_router.post("/sessions/{session_id}/diagnosis")
async def guess_diagnosis(session_id: UUID, request: Request) -> Response:
    """Guess the diagnosis. Body: ``{"diagnosis_id": "..."}``."""
    return await _forward(request, f"/sessions/{session_id}/diagnosis", with_body=True)


@api_router.post("/sessions/{session_id}/treatment")
async def choose_treatment(session_id: UUID, request: Request) -> Response:
    """Pick a treatment card. Body: ``{"treatment_id": "..."}``."""
    return await _forward(request, f"/sessions/{session_id}/treatment", with_body=True)


@api_router.get("/diagnoses")
async def list_diagnoses(request: Request) -> Response:
    """Search the diagnosis selector. Query: ``?q=`` with at least three letters."""
    return await _forward(request, "/diagnoses", with_body=False)


async def _forward(request: Request, path: str, *, with_body: bool) -> Response:
    """Hand a request to the game service and hand its answer back unchanged.

    The answer goes back with its own status and body, also when it is an error: the game
    service's "409 rule_violation" is the player's answer, not a failure of ours.

    Args:
        request: The incoming request.
        path: Where to send it on the game service.
        with_body: Whether the route has a request body to pass on.

    Raises:
        HTTPException: With status 413 when the body is too large.
        BoundaryError: When the game service cannot be reached. The shared error handler turns
            it into 503.
    """
    game: GameClient = request.app.state.game
    body = await _read_body(request) if with_body else None
    try:
        reply = await game.send(
            request.method, path, headers=request.headers, query=request.url.query, body=body
        )
    except BoundaryError as exc:
        # __cause__ is the original error that "raise ... from exc" attached.
        if isinstance(exc.__cause__, httpx2.TimeoutException):
            log.error("game_service_timed_out", error=exc.formatted, path=path)
            return error_response(
                HTTPStatus.GATEWAY_TIMEOUT,
                "upstream_timeout",
                "The game is taking too long to answer. Please try again.",
            )
        raise
    if not reply.is_json:
        # Every answer of the game service is JSON. Anything else is not from our code (a
        # proxy's error page, for example) and is not passed on to the browser.
        problem = BoundaryError(
            Boundary.HTTP, "forward", f"status {reply.status_code} with a non-JSON body"
        )
        log.error("game_service_bad_answer", error=problem.formatted, path=path)
        return error_response(
            HTTPStatus.BAD_GATEWAY, "bad_gateway", "The game gave an answer we could not read."
        )
    return Response(
        content=reply.content,
        status_code=reply.status_code,
        media_type="application/json",
        headers=reply.headers,
    )


async def _read_body(request: Request) -> bytes:
    """Read the request body, refusing one that is larger than ``MAX_BODY_BYTES``.

    The declared length is checked first, so an honest oversized request is refused before a
    byte of it is read. A body sent without a length is counted while it streams in, and
    reading stops the moment it grows past the limit.

    Raises:
        HTTPException: With status 413 when the body is too large.
    """
    too_large = HTTPException(
        status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        detail=f"The request body may be at most {MAX_BODY_BYTES} bytes.",
    )
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise too_large
    return bytes(body)


async def _too_many_questions(_request: Request, exc: Exception) -> JSONResponse:
    """Answer 429 when a game session types questions too quickly. Cards are not affected."""
    assert isinstance(exc, TooManyQuestionsError)
    return error_response(
        HTTPStatus.TOO_MANY_REQUESTS,
        "question_rate_limited",
        "The patient needs a rest from questions. The cards still work.",
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


def register_gateway_error_handlers(app: FastAPI) -> None:
    """Attach the gateway's own error handlers to the app."""
    app.add_exception_handler(TooManyQuestionsError, _too_many_questions)
