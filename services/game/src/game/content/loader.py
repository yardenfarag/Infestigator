"""Read the content files from disk and turn them into one checked ``Content`` object.

The game service calls ``load_content`` once at startup, so a mistake in a content file stops the
service from starting instead of surfacing in the middle of a game.
"""

from pathlib import Path
from typing import Final

import yaml
from pydantic import ValidationError

from game.content.models import Content

CONTENT_FILES: Final[dict[str, str]] = {
    "diagnoses": "diagnosis_catalog.yaml",
    "actions": "action_catalog.yaml",
    "treatments": "treatment_catalog.yaml",
    "cases": "cases.yaml",
}
"""Each section of ``Content`` and the file that holds it. The file's only top-level key is the
section name."""


class ContentError(Exception):
    """A content file is missing, is not valid YAML or breaks a content rule."""


def load_content(content_dir: Path) -> Content:
    """Read the four content files in a folder and return them as checked content.

    Raises:
        ContentError: A file cannot be read or parsed, or the content breaks a rule. The message
            names the file or lists every broken rule.
    """
    sections = {
        section: _read_section(content_dir / file_name, section)
        for section, file_name in CONTENT_FILES.items()
    }
    try:
        return Content.model_validate(sections)
    except ValidationError as exc:
        raise ContentError(f"content in '{content_dir}' is not valid: {exc}") from exc


def _read_section(path: Path, section: str) -> object:
    """Return the value under a file's single top-level key.

    Raises:
        ContentError: The file cannot be read, is not valid YAML, or does not hold exactly the
            expected top-level key.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContentError(f"cannot read content file '{path}': {exc}") from exc
    try:
        # safe_load builds only plain data (dicts, lists, strings, numbers), never Python objects.
        document = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ContentError(f"content file '{path}' is not valid YAML: {exc}") from exc
    if not isinstance(document, dict) or set(document) != {section}:
        raise ContentError(
            f"content file '{path}' must have exactly one top-level key, '{section}'"
        )
    return document[section]
