"""The list of all known messages, and decoding of raw bytes into the right one."""

from typing import Final

from pydantic import BaseModel, ConfigDict

from infestigator_contracts.envelope import Envelope, MessagePayload, envelope_class_for
from infestigator_contracts.messages import (
    LabOrderRequestedV1,
    LabReportReadyV1,
    LabResultProducedV1,
    PatientRegisteredV1,
)

PAYLOAD_TYPES: Final[tuple[type[MessagePayload], ...]] = (
    PatientRegisteredV1,
    LabOrderRequestedV1,
    LabResultProducedV1,
    LabReportReadyV1,
)
"""Every payload class that exists. Decoding and JSON Schema export both read this one list."""

_PAYLOADS_BY_NAME: Final[dict[tuple[str, int], type[MessagePayload]]] = {
    (payload_cls.message_type, payload_cls.version): payload_cls for payload_cls in PAYLOAD_TYPES
}


class UnknownMessageTypeError(ValueError):
    """Raised when a message names a type and version that is not in ``PAYLOAD_TYPES``."""


class _EnvelopeHeader(BaseModel):
    """Just the two envelope fields needed to pick the payload class. Everything else is ignored."""

    model_config = ConfigDict(extra="ignore")

    type: str
    version: int


def payload_class_for(message_type: str, version: int) -> type[MessagePayload]:
    """Find the payload class for a message type and version.

    Raises:
        UnknownMessageTypeError: If no such message is registered.
    """
    try:
        return _PAYLOADS_BY_NAME[(message_type, version)]
    except KeyError:
        raise UnknownMessageTypeError(f"unknown message {message_type}.v{version}") from None


def decode(raw: bytes | str) -> Envelope[MessagePayload]:
    """Turn the raw JSON of a message into a validated envelope.

    Decoding happens in two passes: first read only ``type`` and ``version`` to learn which payload
    class applies, then validate the whole message against it.

    Args:
        raw: The message body as received from the queue.

    Returns:
        The validated envelope. Its ``payload`` is an instance of the matching payload class.

    Raises:
        pydantic.ValidationError: If the JSON is malformed or a field is missing or invalid.
        UnknownMessageTypeError: If the type and version are not registered.
    """
    header = _EnvelopeHeader.model_validate_json(raw)
    payload_cls = payload_class_for(header.type, header.version)
    return envelope_class_for(payload_cls).model_validate_json(raw)
