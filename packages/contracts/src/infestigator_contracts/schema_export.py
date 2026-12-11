"""Export every message as a JSON Schema file.

JSON Schema is a language-neutral description of a JSON shape. Exporting it lets code that is not
Python (the TypeScript web app, other teams, documentation) check messages against the same rules.
The exported files are committed, and a test fails if they no longer match the models.
"""

import json
from pathlib import Path
from typing import Any

from infestigator_contracts.envelope import envelope_class_for
from infestigator_contracts.registry import PAYLOAD_TYPES


def build_schemas() -> dict[str, dict[str, Any]]:
    """Build the JSON Schema of every message, keyed by qualified name such as ``"X.v1"``."""
    return {
        payload_cls.qualified_name(): envelope_class_for(payload_cls).model_json_schema()
        for payload_cls in PAYLOAD_TYPES
    }


def render_schema(schema: dict[str, Any]) -> str:
    """Turn one schema into the exact text stored on disk.

    Sorted keys and a fixed indent keep the output stable, so a re-export with no model changes
    produces no diff.
    """
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def schema_file_name(qualified_name: str) -> str:
    """Return the file name for a message, for example ``"LabOrderRequested.v1.json"``."""
    return f"{qualified_name}.json"


def write_schemas(directory: Path) -> list[Path]:
    """Write every schema into ``directory`` and return the paths written."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for qualified_name, schema in build_schemas().items():
        path = directory / schema_file_name(qualified_name)
        # newline="\n" stops Windows from converting line endings to CRLF.
        path.write_text(render_schema(schema), encoding="utf-8", newline="\n")
        written.append(path)
    return written


def find_drift(directory: Path) -> list[str]:
    """Compare the schema files in ``directory`` with the current models.

    Returns:
        One human-readable problem per out-of-date, missing or leftover file. Empty when the files
        match the models exactly.
    """
    problems: list[str] = []
    expected = {schema_file_name(name): render_schema(s) for name, s in build_schemas().items()}
    for file_name, text in expected.items():
        path = directory / file_name
        if not path.exists():
            problems.append(f"missing: {file_name}")
        elif path.read_text(encoding="utf-8") != text:
            problems.append(f"out of date: {file_name}")
    present = {path.name for path in directory.glob("*.json")} if directory.exists() else set()
    problems.extend(f"leftover: {name}" for name in sorted(present - expected.keys()))
    return problems
