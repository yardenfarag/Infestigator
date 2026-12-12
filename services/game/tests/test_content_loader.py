"""Tests for reading content files from disk, using small files in a temporary folder."""

from pathlib import Path

import pytest
from game.content import CONTENT_FILES, ContentError, load_content

VALID_FILES = {
    "diagnosis_catalog.yaml": """
diagnoses:
  - {id: wobblia-testii, name: Wobblia testii, disease: Wobbliasis}
""",
    "action_catalog.yaml": """
actions:
  - {id: travel, kind: interview, label: "Been anywhere?", default_result: "No trips."}
""",
    "treatment_catalog.yaml": """
treatments:
  - {id: pill-a, label: Pill A, blurb: A pill.}
  - {id: pill-b, label: Pill B, blurb: A pill.}
  - {id: pill-c, label: Pill C, blurb: A pill.}
  - {id: pill-d, label: Pill D, blurb: A pill.}
""",
    "cases.yaml": """
cases:
  - slug: wobbly-walker
    diagnosis: wobblia-testii
    patient: {name: Sam Sample, age: 30, sex: F, voice: Cheerful.}
    intake: ["Feels wobbly."]
    results:
      travel: {text: "Visited a swamp."}
    treatment:
      options: [pill-a, pill-b, pill-c, pill-d]
      correct: pill-a
      note: Pill A works.
    lesson:
      headline: Wobblia testii
      how_you_get_it: Swamps.
      what_it_does: Wobbling.
      how_to_avoid_it: Avoid swamps.
      fun_fact: It is made up.
""",
}


@pytest.fixture
def content_dir(tmp_path: Path) -> Path:
    """Return a temporary folder holding four small, valid content files."""
    for file_name, text in VALID_FILES.items():
        (tmp_path / file_name).write_text(text, encoding="utf-8")
    return tmp_path


def test_the_test_files_cover_every_content_file() -> None:
    """Guard: if a content file is added, these tests must learn about it."""
    assert set(VALID_FILES) == set(CONTENT_FILES.values())


def test_valid_files_load(content_dir: Path) -> None:
    """Four valid files become one content object."""
    content = load_content(content_dir)

    assert content.result_for("wobbly-walker", "travel").text == "Visited a swamp."


def test_missing_file_is_reported_by_name(content_dir: Path) -> None:
    """A missing file names itself in the error."""
    (content_dir / "cases.yaml").unlink()

    with pytest.raises(ContentError, match=r"cannot read content file .*cases\.yaml"):
        load_content(content_dir)


def test_broken_yaml_is_reported_by_name(content_dir: Path) -> None:
    """A file that is not valid YAML names itself in the error."""
    (content_dir / "cases.yaml").write_text("cases: [unclosed", encoding="utf-8")

    with pytest.raises(ContentError, match=r"cases\.yaml' is not valid YAML"):
        load_content(content_dir)


@pytest.mark.parametrize(
    "text", ["", "- just\n- a list\n", "wrong_key: []\n", "cases: []\nextra: 1"]
)
def test_file_must_hold_exactly_its_own_top_level_key(content_dir: Path, text: str) -> None:
    """Each file holds one section, under one known key."""
    (content_dir / "cases.yaml").write_text(text, encoding="utf-8")

    with pytest.raises(ContentError, match="must have exactly one top-level key, 'cases'"):
        load_content(content_dir)


def test_broken_rule_is_reported_as_content_error(content_dir: Path) -> None:
    """A rule broken across files surfaces as one ContentError that explains the rule."""
    (content_dir / "diagnosis_catalog.yaml").write_text(
        "diagnoses:\n  - {id: other-parasite, name: Other parasite, disease: Otherosis}\n",
        encoding="utf-8",
    )

    with pytest.raises(ContentError, match="unknown diagnosis 'wobblia-testii'"):
        load_content(content_dir)
