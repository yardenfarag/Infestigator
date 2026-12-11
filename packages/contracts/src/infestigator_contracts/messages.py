"""The four messages that flow between services.

Flow of one lab test::

    game --PatientRegistered--> integration          (once per game)
    game --LabOrderRequested--> lab
    lab  --LabResultProduced--> integration
    integration --LabReportReady--> game

The three messages that carry HL7 hold the raw HL7v2 text in the ``hl7`` field. The other fields
repeat a few IDs from inside that text so a consumer can log and route a message without parsing
HL7 first.
"""

from typing import Annotated, ClassVar
from uuid import UUID

from pydantic import Field

from infestigator_contracts.envelope import MessagePayload

# ``Annotated`` attaches validation rules and a description to a plain type. Defining each one once
# here means every message that has, say, a patient ID applies exactly the same rules to it.
SessionId = Annotated[UUID, Field(description="The game session this message belongs to.")]
PatientId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=32,
        description="Synthetic medical record number of the patient, as sent in HL7 field PID-3.",
    ),
]
OrderId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=32,
        description="ID the game gave the lab order (the HL7 placer order number, ORC-2).",
    ),
]
Hl7Text = Annotated[
    str,
    Field(
        min_length=1,
        description="A raw HL7v2 message. Segments are separated by carriage returns.",
    ),
]


class PatientRegisteredV1(MessagePayload):
    """A new patient was registered at the start of a game. Carries an HL7 ADT^A04 message."""

    message_type: ClassVar[str] = "PatientRegistered"
    version: ClassVar[int] = 1
    routing_key: ClassVar[str] = "hl7.adt.a04"

    session_id: SessionId
    patient_id: PatientId
    hl7: Hl7Text


class LabOrderRequestedV1(MessagePayload):
    """The player ordered a lab test. Carries an HL7 ORM^O01 order message."""

    message_type: ClassVar[str] = "LabOrderRequested"
    version: ClassVar[int] = 1
    routing_key: ClassVar[str] = "lab.order.requested"

    session_id: SessionId
    patient_id: PatientId
    order_id: OrderId
    test_code: str = Field(
        min_length=1,
        max_length=64,
        description="Code of the ordered test in our test catalog.",
    )
    hl7: Hl7Text


class LabResultProducedV1(MessagePayload):
    """The lab finished a test. Carries the HL7 ORU^R01 result and where the raw copy is stored."""

    message_type: ClassVar[str] = "LabResultProduced"
    version: ClassVar[int] = 1
    routing_key: ClassVar[str] = "hl7.oru.r01"

    session_id: SessionId
    order_id: OrderId
    hl7: Hl7Text
    s3_key: str = Field(
        min_length=1,
        description="Object key of the archived raw HL7 message in S3 storage.",
    )


class LabReportReadyV1(MessagePayload):
    """A lab result was mapped to FHIR and stored, so the game can show it to the player."""

    message_type: ClassVar[str] = "LabReportReady"
    version: ClassVar[int] = 1
    routing_key: ClassVar[str] = "lab.report.ready"

    session_id: SessionId
    order_id: OrderId
    diagnostic_report_id: str = Field(
        min_length=1,
        max_length=64,
        description="ID of the stored FHIR DiagnosticReport resource.",
    )
