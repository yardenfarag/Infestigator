"""Versioned message models shared by every Infestigator service.

This package is the single definition of what travels over RabbitMQ. Services import the models
from here and never define their own copies.
"""

from infestigator_contracts.envelope import (
    CORRELATION_ID_PATTERN,
    Envelope,
    MessagePayload,
    envelope_class_for,
    wrap,
)
from infestigator_contracts.messages import (
    LabOrderRequestedV1,
    LabReportReadyV1,
    LabResultProducedV1,
    PatientRegisteredV1,
)
from infestigator_contracts.registry import (
    PAYLOAD_TYPES,
    UnknownMessageTypeError,
    decode,
    payload_class_for,
)

__all__ = [
    "CORRELATION_ID_PATTERN",
    "PAYLOAD_TYPES",
    "Envelope",
    "LabOrderRequestedV1",
    "LabReportReadyV1",
    "LabResultProducedV1",
    "MessagePayload",
    "PatientRegisteredV1",
    "UnknownMessageTypeError",
    "decode",
    "envelope_class_for",
    "payload_class_for",
    "wrap",
]
