"""The game service's HTTP routes.

The gateway calls these on the player's behalf. Each route does three things only: read the
request, call one use case in ``service.py``, and turn the result into a view. What can go wrong
in a game is turned into an HTTP error by the handlers at the bottom of this file.
"""

from http import HTTPStatus
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse
from infestigator_common import BoundaryError
from infestigator_common.web import error_response
from pydantic import BaseModel, ConfigDict, StringConstraints

from game.agents.guardrails import MAX_QUESTION_LENGTH
from game.content import ContentId
from game.content.search import QueryTooShortError, search_diagnoses
from game.domain import (
    BudgetExhaustedError,
    IdempotencyConflictError,
    InvalidTokenError,
    LlmUnavailableError,
    SessionNotFoundError,
    UnknownChoiceError,
)
from game.rules import RuleViolationError
from game.service import GameService
from game.views import DiagnosisView, SessionView, StartedView, diagnosis_view, session_view

log = structlog.get_logger(__name__)

health_router = APIRouter(tags=["health"])
game_router = APIRouter(tags=["game"])

BEARER_PREFIX = "bearer "


class Body(BaseModel):
    """Base for request bodies: unknown fields are an error, so typos are noticed."""

    model_config = ConfigDict(extra="forbid")


class PlayActionBody(Body):
    """Request to play an action card."""

    action_id: ContentId


class QuestionBody(Body):
    """Request to ask the patient a typed question."""

    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_LENGTH),
    ]


class GuessBody(Body):
    """Request to guess the diagnosis."""

    diagnosis_id: ContentId


class TreatmentBody(Body):
    """Request to pick a treatment card."""

    treatment_id: ContentId


def get_service(request: Request) -> GameService:
    """Return the game service built at startup."""
    service: GameService = request.app.state.service
    return service


def bearer_token(authorization: Annotated[str | None, Header()] = None) -> str:
    """Read the session token from the ``Authorization: Bearer <token>`` header.

    Raises:
        InvalidTokenError: The header is missing or is not a bearer token.
    """
    if authorization is None or not authorization.lower().startswith(BEARER_PREFIX):
        raise InvalidTokenError("no bearer token")
    token = authorization[len(BEARER_PREFIX) :].strip()
    if not token:
        raise InvalidTokenError("empty bearer token")
    return token


Service = Annotated[GameService, Depends(get_service)]
Token = Annotated[str, Depends(bearer_token)]
IdempotencyKey = Annotated[
    str | None,
    Header(
        pattern=r"^[A-Za-z0-9._-]{8,64}$",
        description="Send the same key when retrying a request, so the move is played only once.",
    ),
]


@health_router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: say the process is up. If this fails, the container should be restarted."""
    return {"status": "ok"}


@health_router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    """Readiness: say whether the service can do useful work, which it can when Postgres answers."""
    service: GameService = request.app.state.service
    try:
        await service.ping()
    except BoundaryError as exc:
        # Deliberately continuing after an error: report "not ready" and log why.
        log.warning("not_ready", error=exc.formatted)
        return JSONResponse(
            {"status": "not_ready", "checks": {"postgres": "unreachable"}},
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
        )
    return JSONResponse({"status": "ready", "checks": {"postgres": "ok"}})


@game_router.post("/sessions", status_code=HTTPStatus.CREATED)
async def start_session(service: Service) -> StartedView:
    """Start a game with a random case. The token in the answer is shown only this once."""
    session, token = await service.start()
    return StartedView(token=token, session=session_view(service.content, session))


@game_router.get("/sessions/{session_id}")
async def get_session(session_id: UUID, service: Service, token: Token) -> SessionView:
    """Return the game as the player may see it right now."""
    session = await service.get(session_id, token)
    return session_view(service.content, session)


@game_router.post("/sessions/{session_id}/actions")
async def play_action(
    session_id: UUID,
    body: PlayActionBody,
    service: Service,
    token: Token,
    idempotency_key: IdempotencyKey = None,
) -> SessionView:
    """Play an action card. The result is the newest entry of ``actions`` in the answer."""
    session = await service.play_action(session_id, token, body.action_id, idempotency_key)
    return session_view(service.content, session)


@game_router.post("/sessions/{session_id}/questions")
async def ask_question(
    session_id: UUID,
    body: QuestionBody,
    service: Service,
    token: Token,
    idempotency_key: IdempotencyKey = None,
) -> SessionView:
    """Ask the patient a typed question. It uses the round, like an action card."""
    session = await service.ask(session_id, token, body.question, idempotency_key)
    return session_view(service.content, session)


@game_router.post("/sessions/{session_id}/diagnosis")
async def guess_diagnosis(
    session_id: UUID,
    body: GuessBody,
    service: Service,
    token: Token,
    idempotency_key: IdempotencyKey = None,
) -> SessionView:
    """Guess the diagnosis. One guess per round."""
    session = await service.guess(session_id, token, body.diagnosis_id, idempotency_key)
    return session_view(service.content, session)


@game_router.post("/sessions/{session_id}/treatment")
async def choose_treatment(
    session_id: UUID,
    body: TreatmentBody,
    service: Service,
    token: Token,
    idempotency_key: IdempotencyKey = None,
) -> SessionView:
    """Pick a treatment card after a correct diagnosis. This ends the game."""
    session = await service.choose_treatment(session_id, token, body.treatment_id, idempotency_key)
    return session_view(service.content, session)


@game_router.get("/diagnoses")
async def list_diagnoses(
    service: Service,
    q: Annotated[str, Query(max_length=64, description="At least three letters.")],
) -> list[DiagnosisView]:
    """Search the diagnosis selector. Fewer than three letters is refused."""
    return [diagnosis_view(diagnosis) for diagnosis in search_diagnoses(service.content, q)]


async def _session_not_found(_request: Request, _exc: Exception) -> JSONResponse:
    """Answer 404 for a session id that does not exist."""
    return error_response(HTTPStatus.NOT_FOUND, "not_found", "There is no such game.")


async def _invalid_token(_request: Request, _exc: Exception) -> JSONResponse:
    """Answer 401 for a missing or wrong session token."""
    return error_response(
        HTTPStatus.UNAUTHORIZED,
        "unauthorized",
        "This request does not carry the game's token.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _unknown_choice(_request: Request, exc: Exception) -> JSONResponse:
    """Answer 422 for an action, diagnosis or treatment that does not exist."""
    return error_response(HTTPStatus.UNPROCESSABLE_ENTITY, "unknown_choice", str(exc))


async def _query_too_short(_request: Request, exc: Exception) -> JSONResponse:
    """Answer 422 for a diagnosis search with fewer than three letters."""
    return error_response(HTTPStatus.UNPROCESSABLE_ENTITY, "query_too_short", str(exc))


async def _rule_violation(_request: Request, exc: Exception) -> JSONResponse:
    """Answer 409 for a move the rules do not allow right now."""
    return error_response(HTTPStatus.CONFLICT, "rule_violation", str(exc))


async def _idempotency_conflict(_request: Request, _exc: Exception) -> JSONResponse:
    """Answer 409 when an idempotency key is reused for a different move."""
    return error_response(
        HTTPStatus.CONFLICT,
        "idempotency_conflict",
        "This Idempotency-Key was already used for a different move.",
    )


async def _llm_unavailable(_request: Request, _exc: Exception) -> JSONResponse:
    """Answer 503 when a typed question could not be handled. The round was not used."""
    return error_response(
        HTTPStatus.SERVICE_UNAVAILABLE,
        "llm_unavailable",
        "The patient did not catch that. Try again, or play a card.",
    )


async def _budget_exhausted(_request: Request, _exc: Exception) -> JSONResponse:
    """Answer 429 when the session has used its language-model budget. Cards still work."""
    return error_response(
        HTTPStatus.TOO_MANY_REQUESTS,
        "budget_exhausted",
        "The patient needs a rest from questions. The cards still work.",
    )


def register_game_error_handlers(app: FastAPI) -> None:
    """Attach the handlers that turn game errors into HTTP errors."""
    app.add_exception_handler(SessionNotFoundError, _session_not_found)
    app.add_exception_handler(InvalidTokenError, _invalid_token)
    app.add_exception_handler(UnknownChoiceError, _unknown_choice)
    app.add_exception_handler(QueryTooShortError, _query_too_short)
    app.add_exception_handler(RuleViolationError, _rule_violation)
    app.add_exception_handler(IdempotencyConflictError, _idempotency_conflict)
    app.add_exception_handler(LlmUnavailableError, _llm_unavailable)
    app.add_exception_handler(BudgetExhaustedError, _budget_exhausted)
