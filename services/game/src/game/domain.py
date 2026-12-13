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
    """What a player can do in a game. A typed question takes the place of an action card."""

    ACTION = "action"
    QUESTION = "question"
    GUESS = "guess"
    TREATMENT = "treatment"


@dataclass(frozen=True, slots=True)
class Move:
    """One thing the player did, and what came of it.

    Attributes:
        round: The round the move belongs to.
        kind: What the player did.
        choice_id: What they chose: an action id, a diagnosis id or a treatment id. For a typed
            question it is always ``question``; the text is in ``result``.
        result: What they were shown. For an action: ``text`` and maybe ``illustration``.
            For a question: ``question``, ``text``, ``topics`` and ``refusal``. For a guess
            or a treatment: ``correct``.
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


@dataclass(frozen=True, slots=True)
class LlmCall:
    """One call to a language model, for the cost log and the token budget.

    Attributes:
        agent: Which agent made the call: ``patient`` or ``game_master``.
        model: OpenRouter model identifier.
        prompt_tokens: Tokens sent. 0 when the call failed before an answer arrived.
        completion_tokens: Tokens the model wrote.
        cost_usd: Price in dollars, when the API reported it.
        latency_ms: How long the call took. 0 when it failed.
        outcome: ``ok``, ``error`` (the call failed), ``invalid`` (empty or too long),
            ``truncated`` (cut off by the token limit), ``leak`` (the reply named a parasite)
            or ``bad_tool_call``.
    """

    agent: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float | None
    latency_ms: float
    outcome: str

    @property
    def tokens(self) -> int:
        """Return the tokens this call counts against a session's budget."""
        return self.prompt_tokens + self.completion_tokens


class SessionNotFoundError(Exception):
    """There is no session with the given id."""


class InvalidTokenError(Exception):
    """The request carries no token, or one that does not belong to the session."""


class UnknownChoiceError(Exception):
    """The player chose an action, diagnosis or treatment that does not exist in this game."""


class IdempotencyConflictError(Exception):
    """An idempotency key was reused for a different move than the one it was first sent with."""


class LlmUnavailableError(Exception):
    """A typed question could not be handled because no language model answered."""


class BudgetExhaustedError(Exception):
    """The session has used all the language-model tokens it is allowed."""
