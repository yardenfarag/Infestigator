"""Tests that the committed JSON Schema files match the Pydantic models."""

from pathlib import Path

from infestigator_contracts import PAYLOAD_TYPES
from infestigator_contracts.schema_export import build_schemas, find_drift, write_schemas

COMMITTED_SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"


def test_committed_schemas_match_the_models() -> None:
    """The schema files in the repo are exactly what the models produce today.

    This is the drift guard: the files are a second copy of the models, so changing a model
    without re-exporting must fail. Fix with: uv run python scripts/export_schemas.py
    """
    assert find_drift(COMMITTED_SCHEMA_DIR) == []


def test_there_is_one_schema_per_message() -> None:
    """Every registered message is exported, under its qualified name."""
    assert set(build_schemas()) == {payload_cls.qualified_name() for payload_cls in PAYLOAD_TYPES}


def test_schema_describes_envelope_and_payload_fields() -> None:
    """A schema lists the envelope's required fields and includes the payload's own fields."""
    schema = build_schemas()["LabOrderRequested.v1"]

    assert set(schema["required"]) == {
        "message_id",
        "correlation_id",
        "type",
        "version",
        "occurred_at",
        "producer",
        "payload",
    }
    assert "test_code" in schema["$defs"]["LabOrderRequestedV1"]["properties"]


def test_find_drift_reports_missing_changed_and_leftover_files(tmp_path: Path) -> None:
    """Each kind of mismatch between files and models is reported by name."""
    written = write_schemas(tmp_path)
    assert find_drift(tmp_path) == []

    written[0].unlink()
    written[1].write_text("{}\n", encoding="utf-8")
    (tmp_path / "Retired.v1.json").write_text("{}\n", encoding="utf-8")

    assert sorted(find_drift(tmp_path)) == [
        "leftover: Retired.v1.json",
        f"missing: {written[0].name}",
        f"out of date: {written[1].name}",
    ]
