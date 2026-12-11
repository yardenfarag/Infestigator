"""The envelope that wraps every message sent between services.

Every message on RabbitMQ has the same outer shape (the envelope) and a different inner shape
(the payload). Keeping the outer shape identical means tracing, duplicate detection and versioning
work the same way for every message, whatever it carries.
"""

from datetime import UTC, datetime
from typing import ClassVar, Final, Self, cast
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

CORRELATION_ID_PATTERN: Final = r"^[A-Za-z0-9._-]{8,64}$"
"""What a correlation ID may look like: 8 to 64 letters, digits, dots, underscores or dashes.

This is the single definition. The gateway uses it to check the incoming HTTP header, so a caller
cannot smuggle line breaks or huge strings into our logs and messages.
"""


class MessagePayload(BaseModel):
    """Base class for the inner part of a message.

    Each subclass sets three class-level constants that describe it on the wire:

    Attributes:
        message_type: The name of the message, for example ``"LabOrderRequested"``.
        version: The version of this payload shape, starting at 1. A breaking change to the fields
            means a new class with the next version, never an edit to an existing one.
        routing_key: The RabbitMQ routing key this message is published with.

    ``ClassVar`` tells Pydantic these are constants of the class and not fields of the message.
    ``frozen=True`` makes instances read-only, and ``extra="forbid"`` rejects unknown fields, so a
    typo in a field name fails loudly and is not silently dropped.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    message_type: ClassVar[str]
    version: ClassVar[int]
    routing_key: ClassVar[str]

    @classmethod
    def qualified_name(cls) -> str:
        """Return the name and version together, for example ``"LabOrderRequested.v1"``."""
        return f"{cls.message_type}.v{cls.version}"


class Envelope[PayloadT: MessagePayload](BaseModel):
    """The outer shape of every message.

    The square brackets make this class generic: ``Envelope[LabOrderRequestedV1]`` is an envelope
    whose payload must be a ``LabOrderRequestedV1``. It is the same idea as ``Envelope<T>`` in
    TypeScript, except Pydantic also validates the payload at runtime.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    message_id: UUID = Field(
        description="Unique ID of this message. Consumers use it to detect and skip duplicates."
    )
    correlation_id: str = Field(
        pattern=CORRELATION_ID_PATTERN,
        description=(
            "ID of the HTTP request that started this chain of work. "
            "It is copied into every message and log line that follows from it."
        ),
    )
    type: str = Field(description="Name of the message, for example 'LabOrderRequested'.")
    version: int = Field(ge=1, description="Version of the payload shape.")
    occurred_at: AwareDatetime = Field(
        description="When the message was created. Must include a timezone."
    )
    producer: str = Field(min_length=1, description="Name of the service that created the message.")
    payload: PayloadT = Field(description="The message content.")

    @model_validator(mode="after")
    def _type_and_version_match_payload(self) -> Self:
        """Reject an envelope whose ``type`` or ``version`` disagrees with its payload class."""
        payload_cls = type(self.payload)
        expected = (payload_cls.message_type, payload_cls.version)
        if (self.type, self.version) != expected:
            raise ValueError(
                f"envelope says {self.type}.v{self.version} "
                f"but the payload is {payload_cls.qualified_name()}"
            )
        return self


def envelope_class_for[PayloadT: MessagePayload](
    payload_cls: type[PayloadT],
) -> type[Envelope[PayloadT]]:
    """Return the envelope class for one payload class, chosen at runtime.

    Writing ``Envelope[LabOrderRequestedV1]`` in code only works when the payload class is known
    while typing. When it is held in a variable (for example while decoding a message whose type
    we just read), this function does the same thing. The ``cast`` only informs the type checker;
    it does nothing at runtime.
    """
    return cast("type[Envelope[PayloadT]]", Envelope.__class_getitem__(payload_cls))


def wrap[PayloadT: MessagePayload](
    payload: PayloadT, *, correlation_id: str, producer: str
) -> Envelope[PayloadT]:
    """Put a payload into a new envelope, ready to publish.

    The message ID and timestamp are generated here, and ``type`` and ``version`` are read from the
    payload class, so a publisher cannot get them wrong.

    Args:
        payload: The message content.
        correlation_id: The correlation ID of the request being handled.
        producer: Name of the publishing service, for example ``"game"``.

    Returns:
        The envelope containing the payload.
    """
    payload_cls = type(payload)
    return envelope_class_for(payload_cls)(
        message_id=uuid4(),
        correlation_id=correlation_id,
        type=payload_cls.message_type,
        version=payload_cls.version,
        occurred_at=datetime.now(UTC),
        producer=producer,
        payload=payload,
    )
