"""Stores and loads game sessions in Postgres. The only module that talks to the database.

Every method is a boundary: database failures leave here as ``BoundaryError``. Errors that are
about the game and not about the database (no such session, a move the rules refuse) pass through
unchanged.
"""

from collections.abc import Callable, Sequence
from uuid import UUID

from infestigator_common import Boundary, BoundaryError
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from game.db.tables import LlmCallRow, MoveRow, SessionRow
from game.domain import Change, GameSession, LlmCall, Move, MoveKind, SessionNotFoundError
from game.rules import GameState, GameStatus

Decide = Callable[[GameSession], Change | None]
"""Decides what a move changes, given the session as it is right now.

Returns the change to store, or ``None`` to store nothing. May raise to refuse the move.
"""

_DATABASE_ERRORS = (SQLAlchemyError, OSError, TimeoutError)
"""What a failing database call can raise: SQLAlchemy's own errors (which wrap the driver's),
network errors and timeouts."""


class SessionStore:
    """Reads and writes game sessions."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        """Keep the factory that opens a database session (one unit of work) on demand."""
        self._sessions = sessions

    async def ping(self) -> None:
        """Run a trivial query to prove the database answers.

        Raises:
            BoundaryError: The database cannot be reached.
        """
        try:
            async with self._sessions() as db:
                await db.execute(text("SELECT 1"))
        except _DATABASE_ERRORS as exc:
            raise BoundaryError(Boundary.DATABASE, "SessionStore.ping", exc) from exc

    async def create(self, session: GameSession) -> None:
        """Store a new session.

        Raises:
            BoundaryError: The database call failed.
        """
        try:
            async with self._sessions() as db, db.begin():
                db.add(
                    SessionRow(
                        id=session.id,
                        token_hash=session.token_hash,
                        case_slug=session.case_slug,
                        score=session.score,
                        correlation_id=session.correlation_id,
                        **_state_columns(session.state),
                    )
                )
        except _DATABASE_ERRORS as exc:
            raise BoundaryError(Boundary.DATABASE, "SessionStore.create", exc) from exc

    async def get(self, session_id: UUID) -> GameSession:
        """Load a session with its moves.

        Raises:
            SessionNotFoundError: There is no such session.
            BoundaryError: The database call failed.
        """
        try:
            async with self._sessions() as db:
                row = await db.get(SessionRow, session_id)
                if row is None:
                    raise SessionNotFoundError(str(session_id))
                return _to_session(row, await _moves_of(db, session_id))
        except _DATABASE_ERRORS as exc:
            raise BoundaryError(Boundary.DATABASE, "SessionStore.get", exc) from exc

    async def update(self, session_id: UUID, decide: Decide) -> GameSession:
        """Apply one move to a session: load it, let ``decide`` judge the move, store the result.

        All three steps happen in one transaction, and the session's row is locked for its
        duration (``SELECT ... FOR UPDATE``). Two requests for the same session therefore run one
        after the other, and the second sees what the first stored. Without the lock, a double
        click could play the same round twice.

        ``decide`` must be quick and must not do I/O: the lock is held while it runs.

        Returns:
            The session after the move, or unchanged when ``decide`` returned ``None``.

        Raises:
            SessionNotFoundError: There is no such session.
            BoundaryError: The database call failed.
            Exception: Whatever ``decide`` raises. Nothing is stored in that case.
        """
        try:
            async with self._sessions() as db, db.begin():
                row = await db.scalar(
                    select(SessionRow).where(SessionRow.id == session_id).with_for_update()
                )
                if row is None:
                    raise SessionNotFoundError(str(session_id))
                session = _to_session(row, await _moves_of(db, session_id))

                change = decide(session)
                if change is None:
                    return session

                for column, value in _state_columns(change.state).items():
                    setattr(row, column, value)
                row.score = change.score
                db.add(
                    MoveRow(
                        session_id=session_id,
                        round=change.move.round,
                        kind=change.move.kind.value,
                        choice_id=change.move.choice_id,
                        result=change.move.result,
                        idempotency_key=change.move.idempotency_key,
                    )
                )
                return GameSession(
                    id=session.id,
                    token_hash=session.token_hash,
                    case_slug=session.case_slug,
                    state=change.state,
                    score=change.score,
                    correlation_id=session.correlation_id,
                    moves=(*session.moves, change.move),
                )
        except _DATABASE_ERRORS as exc:
            raise BoundaryError(Boundary.DATABASE, "SessionStore.update", exc) from exc

    async def record_llm_calls(self, session_id: UUID, calls: Sequence[LlmCall]) -> None:
        """Store language-model calls made for a session.

        Raises:
            BoundaryError: The database call failed.
        """
        try:
            async with self._sessions() as db, db.begin():
                db.add_all(
                    LlmCallRow(
                        session_id=session_id,
                        agent=call.agent,
                        model=call.model,
                        prompt_tokens=call.prompt_tokens,
                        completion_tokens=call.completion_tokens,
                        cost_usd=call.cost_usd,
                        latency_ms=round(call.latency_ms),
                        outcome=call.outcome,
                    )
                    for call in calls
                )
        except _DATABASE_ERRORS as exc:
            raise BoundaryError(Boundary.DATABASE, "SessionStore.record_llm_calls", exc) from exc

    async def tokens_spent(self, session_id: UUID) -> int:
        """Return how many language-model tokens a session has used so far.

        Raises:
            BoundaryError: The database call failed.
        """
        try:
            async with self._sessions() as db:
                total = await db.scalar(
                    select(
                        func.coalesce(
                            func.sum(LlmCallRow.prompt_tokens + LlmCallRow.completion_tokens), 0
                        )
                    ).where(LlmCallRow.session_id == session_id)
                )
                return int(total or 0)
        except _DATABASE_ERRORS as exc:
            raise BoundaryError(Boundary.DATABASE, "SessionStore.tokens_spent", exc) from exc


async def _moves_of(db: AsyncSession, session_id: UUID) -> Sequence[MoveRow]:
    """Load a session's moves, oldest first."""
    result = await db.scalars(
        select(MoveRow).where(MoveRow.session_id == session_id).order_by(MoveRow.id)
    )
    return result.all()


def _state_columns(state: GameState) -> dict[str, object]:
    """Return the session columns that hold the rules' state, by column name."""
    return {
        "status": state.status.value,
        "round": state.round,
        "wrong_guesses": state.wrong_guesses,
        "guessed_this_round": state.guessed_this_round,
        "treatment_correct": state.treatment_correct,
    }


def _to_session(row: SessionRow, moves: Sequence[MoveRow]) -> GameSession:
    """Turn database rows into the session the rest of the service works with."""
    return GameSession(
        id=row.id,
        token_hash=row.token_hash,
        case_slug=row.case_slug,
        state=GameState(
            status=GameStatus(row.status),
            round=row.round,
            wrong_guesses=row.wrong_guesses,
            guessed_this_round=row.guessed_this_round,
            treatment_correct=row.treatment_correct,
        ),
        score=row.score,
        correlation_id=row.correlation_id,
        moves=tuple(
            Move(
                round=move.round,
                kind=MoveKind(move.kind),
                choice_id=move.choice_id,
                result=move.result,
                idempotency_key=move.idempotency_key,
            )
            for move in moves
        ),
    )
