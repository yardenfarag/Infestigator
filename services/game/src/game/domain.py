"""The game service's own vocabulary: a session, its moves, and what can go wrong.

These are plain data classes with no database or web code, so the use cases in ``service.py``
can be read and tested without either.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from game.rules import GameState


class MoveKind(StrEnum):
    """The three things a player can do in a game."""

    ACTION = "action"
    GUESS = "guess"
    TREATMENT = "treatment"


@dataclass(frozen=True, slots=True)
class Move:
    """One thing the player did, and what came of it.

    Attributes:
        round: The round the move belongs to.
        kind: What the player did.
        choice_id: What they chose: an action id, a diagnosis id or a treatment id.
        result: What they were shown. For an action: ``text`` and maybe ``illustration``.
            For a guess or a treatment: ``correct``.
        idempotency_key: The key the client sent with the request, if any.
    """

    round: int
    kind: MoveKind
    choice_id: str
    result: dict[str, Any]
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class GameSession:
    """One game, as stored.

    Attributes:
        id: Public identifier of the session.
        token_hash: SHA-256 of the secret token that proves a request comes from the player.
        case_slug: Which case is being played. Never sent to the player.
        state: Round, guesses and status, as the rules understand them.
        score: Final score, or ``None`` while the game is going.
        correlation_id: Correlation ID of the request that started the game.
        moves: Everything the player did, oldest first.
    """

    id: UUID
    token_hash: str
    case_slug: str
    state: GameState
    score: int | None
    correlation_id: str
    moves: tuple[Move, ...] = ()


@dataclass(frozen=True, slots=True)
class Change:
    """What one move changes in a session: the new state, the final score if any, and the move."""

    state: GameState
    score: int | None
    move: Move


class SessionNotFoundError(Exception):
    """There is no session with the given id."""


class InvalidTokenError(Exception):
    """The request carries no token, or one that does not belong to the session."""


class UnknownChoiceError(Exception):
    """The player chose an action, diagnosis or treatment that does not exist in this game."""


class IdempotencyConflictError(Exception):
    """An idempotency key was reused for a different move than the one it was first sent with."""
