"""Tests for the message envelope and the registry that decodes messages."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from infestigator_contracts import (
    PAYLOAD_TYPES,
    Envelope,
    LabOrderRequestedV1,
    LabReportReadyV1,
    UnknownMessageTypeError,
    decode,
    payload_class_for,
    wrap,
)
from pydantic import ValidationError

CORRELATION_ID = "3f2b7c1e-8a44-4f0e-9c1d-5b6a7d8e9f00"
ORM_O01 = "MSH|^~\\&|INFESTIGATOR|EHR|INFESTILAB|LAB|20261211103000||ORM^O01|MSG00001|P|2.5.1\r"


def make_order() -> LabOrderRequestedV1:
    """Build a valid lab order payload."""
    return LabOrderRequestedV1(
        session_id=uuid4(),
        patient_id="PAT-7F3A",
        order_id="ORD-123",
        test_code="cbc_with_differential",
        hl7=ORM_O01,
    )


def test_wrap_fills_type_version_id_and_time() -> None:
    """wrap() derives type and version from the payload and generates the ID and timestamp."""
    envelope = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game")

    assert envelope.type == "LabOrderRequested"
    assert envelope.version == 1
    assert isinstance(envelope.message_id, UUID)
    assert envelope.occurred_at.tzinfo is not None
    assert envelope.correlation_id == CORRELATION_ID
    assert envelope.producer == "game"


def test_two_wrapped_messages_get_different_ids() -> None:
    """Every message gets its own ID, which is what duplicate detection relies on."""
    first = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game")
    second = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game")

    assert first.message_id != second.message_id


def test_round_trip_through_json_keeps_everything() -> None:
    """A message serialized to JSON and decoded again is equal to the original."""
    original = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game")

    decoded = decode(original.model_dump_json())

    assert decoded == original
    assert isinstance(decoded.payload, LabOrderRequestedV1)
    assert decoded.payload.hl7 == ORM_O01


def test_decode_accepts_bytes() -> None:
    """Queue bodies arrive as bytes, so decode() must take them directly."""
    original = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game")

    assert decode(original.model_dump_json().encode()) == original


def test_decode_rejects_unknown_type() -> None:
    """A message type nobody registered is refused with a specific error."""
    body = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game").model_dump_json()

    with pytest.raises(UnknownMessageTypeError, match=r"Mystery\.v1"):
        decode(body.replace('"LabOrderRequested"', '"Mystery"'))


def test_decode_rejects_unknown_version() -> None:
    """A known type in a version we do not have is refused too."""
    body = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game").model_dump_json()

    with pytest.raises(UnknownMessageTypeError, match=r"LabOrderRequested\.v2"):
        decode(body.replace('"version":1', '"version":2'))


def test_decode_rejects_malformed_json() -> None:
    """Text that is not JSON raises a validation error and never crashes with something else."""
    with pytest.raises(ValidationError):
        decode("MSH|this is not json")


def test_decode_rejects_missing_payload_field() -> None:
    """A payload that lacks a required field is refused."""
    envelope = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game")
    data = envelope.model_dump(mode="json")
    del data["payload"]["order_id"]

    with pytest.raises(ValidationError, match="order_id"):
        Envelope[LabOrderRequestedV1].model_validate(data)


def test_unknown_fields_are_rejected() -> None:
    """Extra fields are an error, in the payload and in the envelope."""
    data = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game").model_dump(
        mode="json"
    )

    with pytest.raises(ValidationError, match="surprise"):
        Envelope[LabOrderRequestedV1].model_validate({**data, "surprise": 1})
    with pytest.raises(ValidationError, match="surprise"):
        Envelope[LabOrderRequestedV1].model_validate(
            {**data, "payload": {**data["payload"], "surprise": 1}}
        )


def test_envelope_type_must_match_payload() -> None:
    """An envelope that claims one message type but carries another is refused."""
    report = LabReportReadyV1(session_id=uuid4(), order_id="ORD-123", diagnostic_report_id="dr-1")

    with pytest.raises(ValidationError, match=r"payload is LabReportReady\.v1"):
        Envelope[LabReportReadyV1](
            message_id=uuid4(),
            correlation_id=CORRELATION_ID,
            type="LabOrderRequested",
            version=1,
            occurred_at=datetime.now(UTC),
            producer="integration",
            payload=report,
        )


def test_timestamp_without_timezone_is_rejected() -> None:
    """A time with no timezone is ambiguous, so it is not accepted."""
    data = wrap(make_order(), correlation_id=CORRELATION_ID, producer="game").model_dump(
        mode="json"
    )

    with pytest.raises(ValidationError, match="occurred_at"):
        Envelope[LabOrderRequestedV1].model_validate({**data, "occurred_at": "2026-12-11T10:30:00"})


@pytest.mark.parametrize("bad_id", ["short", "has space in it", "line\nbreak-in-it", "x" * 65])
def test_malformed_correlation_id_is_rejected(bad_id: str) -> None:
    """Correlation IDs that could break log lines or are absurdly long are refused."""
    with pytest.raises(ValidationError, match="correlation_id"):
        wrap(make_order(), correlation_id=bad_id, producer="game")


def test_messages_are_read_only() -> None:
    """A message cannot be changed after it is created."""
    order = make_order()

    with pytest.raises(ValidationError, match="frozen"):
        order.order_id = "ORD-999"  # type: ignore[misc]


def test_every_registered_payload_is_unique_and_findable() -> None:
    """No two payload classes share a name and version, or a routing key."""
    names = [payload_cls.qualified_name() for payload_cls in PAYLOAD_TYPES]
    routing_keys = [payload_cls.routing_key for payload_cls in PAYLOAD_TYPES]

    assert len(set(names)) == len(names)
    assert len(set(routing_keys)) == len(routing_keys)
    for payload_cls in PAYLOAD_TYPES:
        assert payload_class_for(payload_cls.message_type, payload_cls.version) is payload_cls
