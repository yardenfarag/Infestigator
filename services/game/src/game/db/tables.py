"""The game service's tables, as SQLAlchemy models.

These classes describe the tables to Python. The tables themselves are created by the migrations
in ``migrations/versions``. A test compares the two, so they cannot drift apart unnoticed.

All tables live in the ``game`` schema: one Postgres holds every service's data, and each
service keeps to its own schema.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    MetaData,
    Numeric,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA: Final = "game"


class Base(DeclarativeBase):
    """Base class of the game's tables. It puts every table in the ``game`` schema."""

    metadata = MetaData(schema=SCHEMA)


class SessionRow(Base):
    """One game session. The columns after ``case_slug`` mirror ``rules.GameState``."""

    __tablename__ = "sessions"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    token_hash: Mapped[str]
    case_slug: Mapped[str]
    status: Mapped[str]
    round: Mapped[int]
    wrong_guesses: Mapped[int]
    guessed_this_round: Mapped[bool]
    treatment_correct: Mapped[bool | None]
    score: Mapped[int | None]
    correlation_id: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class MoveRow(Base):
    """One thing a player did in a session: an action, a guess or a treatment pick.

    Two rules are enforced by the database itself, so no bug in our code can break them:

    * one move of each kind per round (one action, one guess);
    * an idempotency key is used once per session.
    """

    __tablename__ = "moves"
    __table_args__ = (
        UniqueConstraint("session_id", "round", "kind", name="uq_moves_session_round_kind"),
        UniqueConstraint("session_id", "idempotency_key", name="uq_moves_session_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.sessions.id", ondelete="CASCADE"), index=True
    )
    round: Mapped[int]
    kind: Mapped[str]
    choice_id: Mapped[str]
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    idempotency_key: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LlmCallRow(Base):
    """One call to a language model made for a session: the cost log.

    A session's token use is the sum of these rows, so there is no separate counter to keep in
    step.
    """

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.sessions.id", ondelete="CASCADE"), index=True
    )
    agent: Mapped[str]
    model: Mapped[str]
    prompt_tokens: Mapped[int]
    completion_tokens: Mapped[int]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int]
    outcome: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
