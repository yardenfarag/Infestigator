"""The use cases of the game: start a game, look at it, play a card, guess, pick a treatment.

Each use case follows the same steps: check the request against the content, then let the store
load the session, apply the rules and save the result in one transaction. This module holds no
SQL and no HTTP. The rules themselves live in ``rules.py``.
"""

import random
from collections.abc import Callable, Sequence
from uuid import UUID, uuid4

import structlog
from infestigator_common import get_correlation_id

from game import rules
from game.content import ActionKind, ActionResult, Case, Content
from game.domain import (
    Change,
    GameSession,
    IdempotencyConflictError,
    InvalidTokenError,
    Move,
    MoveKind,
    UnknownChoiceError,
)
from game.labs import LabResults
from game.rules import GameState, GameStatus
from game.store import SessionStore
from game.tokens import hash_token, new_token, token_matches

log = structlog.get_logger(__name__)

CasePicker = Callable[[Sequence[Case]], Case]
"""Chooses the case for a new game. Random in the real service, fixed in tests."""

_ENDED = (GameStatus.WON, GameStatus.LOST)


class GameService:
    """Runs games."""

    def __init__(
        self,
        content: Content,
        store: SessionStore,
        labs: LabResults,
        pick_case: CasePicker = random.choice,
    ) -> None:
        """Wire the service to its content, its storage and its source of lab results."""
        self._content = content
        self._store = store
        self._labs = labs
        self._pick_case = pick_case

    @property
    def content(self) -> Content:
        """The content the games are played with."""
        return self._content

    async def ping(self) -> None:
        """Check that the database answers.

        Raises:
            BoundaryError: The database cannot be reached.
        """
        await self._store.ping()

    async def start(self) -> tuple[GameSession, str]:
        """Start a game with a randomly chosen case.

        Returns:
            The new session and its secret token. The token is returned only here; afterwards
            only its hash exists.

        Raises:
            BoundaryError: The database call failed.
        """
        case = self._pick_case(self._content.cases)
        token = new_token()
        session = GameSession(
            id=uuid4(),
            token_hash=hash_token(token),
            case_slug=case.slug,
            state=GameState(),
            score=None,
            # Outside a request (a script, a test) there is no correlation ID to record.
            correlation_id=get_correlation_id() or "none",
        )
        await self._store.create(session)
        log.info("game_started", session_id=str(session.id), case_slug=case.slug)
        return session, token

    async def get(self, session_id: UUID, token: str) -> GameSession:
        """Return a session, after checking the token.

        Raises:
            SessionNotFoundError: There is no such session.
            InvalidTokenError: The token does not belong to the session.
            BoundaryError: The database call failed.
        """
        session = await self._store.get(session_id)
        _check_token(session, token)
        return session

    async def play_action(
        self, session_id: UUID, token: str, action_id: str, idempotency_key: str | None = None
    ) -> GameSession:
        """Play an action card and return the session with the result as its newest move.

        Raises:
            UnknownChoiceError: There is no such action card.
            SessionNotFoundError: There is no such session.
            InvalidTokenError: The token does not belong to the session.
            RuleViolationError: The rules do not allow a card right now.
            IdempotencyConflictError: The idempotency key was used for a different move.
            BoundaryError: The database call failed.
        """
        action = self._content.actions_by_id.get(action_id)
        if action is None:
            raise UnknownChoiceError(f"There is no action card '{action_id}'.")

        def decide(session: GameSession) -> Change | None:
            """Play the card on the session as it is right now."""
            _check_token(session, token)
            if _is_replay(session, MoveKind.ACTION, action_id, idempotency_key):
                return None
            state = rules.after_action(session.state)
            result = (
                self._labs.result(session.case_slug, action_id)
                if action.kind is ActionKind.LAB
                else self._content.result_for(session.case_slug, action_id)
            )
            return Change(
                state=state,
                score=None,
                move=Move(
                    round=state.round,
                    kind=MoveKind.ACTION,
                    choice_id=action_id,
                    result=_as_stored(result),
                    idempotency_key=idempotency_key,
                ),
            )

        return await self._store.update(session_id, decide)

    async def guess(
        self, session_id: UUID, token: str, diagnosis_id: str, idempotency_key: str | None = None
    ) -> GameSession:
        """Guess the diagnosis and return the session with the guess as its newest move.

        Raises:
            UnknownChoiceError: There is no such diagnosis in the selector.
            SessionNotFoundError: There is no such session.
            InvalidTokenError: The token does not belong to the session.
            RuleViolationError: The rules do not allow a guess right now.
            IdempotencyConflictError: The idempotency key was used for a different move.
            BoundaryError: The database call failed.
        """
        if diagnosis_id not in self._content.diagnoses_by_id:
            raise UnknownChoiceError(f"There is no diagnosis '{diagnosis_id}'.")

        def decide(session: GameSession) -> Change | None:
            """Judge the guess against the session's case."""
            _check_token(session, token)
            if _is_replay(session, MoveKind.GUESS, diagnosis_id, idempotency_key):
                return None
            correct = diagnosis_id == self._content.cases_by_slug[session.case_slug].diagnosis
            state = rules.after_guess(session.state, correct=correct)
            return Change(
                state=state,
                score=_final_score(state),
                move=Move(
                    round=state.round,
                    kind=MoveKind.GUESS,
                    choice_id=diagnosis_id,
                    result={"correct": correct},
                    idempotency_key=idempotency_key,
                ),
            )

        session = await self._store.update(session_id, decide)
        _log_if_ended(session)
        return session

    async def choose_treatment(
        self, session_id: UUID, token: str, treatment_id: str, idempotency_key: str | None = None
    ) -> GameSession:
        """Pick a treatment card and return the finished session.

        Raises:
            SessionNotFoundError: There is no such session.
            InvalidTokenError: The token does not belong to the session.
            UnknownChoiceError: The treatment is not one of the four this case offers.
            RuleViolationError: The game is not at the treatment step.
            IdempotencyConflictError: The idempotency key was used for a different move.
            BoundaryError: The database call failed.
        """

        def decide(session: GameSession) -> Change | None:
            """Judge the pick against the session's case."""
            _check_token(session, token)
            if _is_replay(session, MoveKind.TREATMENT, treatment_id, idempotency_key):
                return None
            # The rules are asked first, so that picking a treatment too early is reported as
            # "not now" and does not reveal which treatments the case offers.
            choice = self._content.cases_by_slug[session.case_slug].treatment
            correct = treatment_id == choice.correct
            state = rules.after_treatment(session.state, correct=correct)
            if treatment_id not in choice.options:
                raise UnknownChoiceError(f"'{treatment_id}' is not one of the treatment cards.")
            return Change(
                state=state,
                score=_final_score(state),
                move=Move(
                    round=state.round,
                    kind=MoveKind.TREATMENT,
                    choice_id=treatment_id,
                    result={"correct": correct},
                    idempotency_key=idempotency_key,
                ),
            )

        session = await self._store.update(session_id, decide)
        _log_if_ended(session)
        return session


def _check_token(session: GameSession, token: str) -> None:
    """Refuse a request whose token does not belong to the session."""
    if not token_matches(token, session.token_hash):
        raise InvalidTokenError(str(session.id))


def _is_replay(
    session: GameSession, kind: MoveKind, choice_id: str, idempotency_key: str | None
) -> bool:
    """Return whether this exact move was already stored under the same idempotency key.

    A client that got no answer (a timeout, a dropped connection) sends the request again with
    the same key. The move must then not be played a second time: the caller returns the session
    as it is.

    Raises:
        IdempotencyConflictError: The key was used before, for a different move.
    """
    if idempotency_key is None:
        return False
    earlier = next((m for m in session.moves if m.idempotency_key == idempotency_key), None)
    if earlier is None:
        return False
    if (earlier.kind, earlier.choice_id) != (kind, choice_id):
        raise IdempotencyConflictError(idempotency_key)
    return True


def _final_score(state: GameState) -> int | None:
    """Return the score when the game has just ended, or ``None`` while it is going."""
    return rules.score(state) if state.status in _ENDED else None


def _as_stored(result: ActionResult) -> dict[str, str]:
    """Return an action result as it is stored with the move, without empty fields."""
    return result.model_dump(exclude_none=True)


def _log_if_ended(session: GameSession) -> None:
    """Log one line when a game is over."""
    if session.state.status in _ENDED:
        log.info(
            "game_ended",
            session_id=str(session.id),
            status=session.state.status.value,
            rounds=session.state.round,
            wrong_guesses=session.state.wrong_guesses,
            score=session.score,
        )
