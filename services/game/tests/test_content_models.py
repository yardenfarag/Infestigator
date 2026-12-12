"""Tests for the content rules, using a tiny made-up content set (no files involved)."""

from typing import Any

import pytest
from game.content import ActionResult, Content
from pydantic import ValidationError


def minimal_content() -> dict[str, Any]:
    """Return the smallest valid content: one case about a made-up parasite.

    Each test changes one thing in a copy of this and checks that the right rule fires.
    """
    return {
        "diagnoses": [
            {
                "id": "wobblia-testii",
                "name": "Wobblia testii",
                "disease": "Wobbliasis",
                "aliases": ["wobble worm"],
            },
            {"id": "decoya-falsa", "name": "Decoya falsa", "disease": "Decoyosis"},
        ],
        "actions": [
            {
                "id": "travel",
                "kind": "interview",
                "label": "Been anywhere?",
                "default_result": "No trips.",
            },
            {
                "id": "abdomen",
                "kind": "exam",
                "label": "Press the belly",
                "default_result": "Soft.",
            },
            {
                "id": "microscopy",
                "kind": "lab",
                "label": "Microscope",
                "default_result": "Nothing seen.",
            },
            {
                "id": "wobblia-antigen",
                "kind": "lab",
                "label": "Wobblia antigen test",
                "default_result": "Negative.",
                "names_organism": True,
            },
        ],
        "treatments": [
            {"id": f"pill-{letter}", "label": f"Pill {letter}", "blurb": "A pill."}
            for letter in "abcde"
        ],
        "cases": [
            {
                "slug": "wobbly-walker",
                "diagnosis": "wobblia-testii",
                "patient": {"name": "Sam Sample", "age": 30, "sex": "F", "voice": "Cheerful."},
                "intake": ["Feels wobbly."],
                "results": {
                    "travel": {"text": "Visited a swamp."},
                    "microscopy": {"text": "Wiggly specks.", "illustration": "wiggly-speck"},
                    "wobblia-antigen": {"text": "Positive: Wobblia antigen detected."},
                },
                "treatment": {
                    "options": ["pill-a", "pill-b", "pill-c", "pill-d"],
                    "correct": "pill-a",
                    "note": "Pill A works.",
                },
                "lesson": {
                    "headline": "Wobblia testii",
                    "how_you_get_it": "Swamps.",
                    "what_it_does": "Wobbling.",
                    "how_to_avoid_it": "Avoid swamps.",
                    "fun_fact": "It is made up.",
                },
            }
        ],
    }


def problems_of(data: dict[str, Any]) -> str:
    """Validate content that is expected to be wrong and return the error text."""
    with pytest.raises(ValidationError) as caught:
        Content.model_validate(data)
    return str(caught.value)


def test_minimal_content_is_valid() -> None:
    """The baseline used by every other test must itself pass."""
    content = Content.model_validate(minimal_content())

    assert [case.slug for case in content.cases] == ["wobbly-walker"]


def test_playable_diagnoses_are_derived_from_cases() -> None:
    """A diagnosis is playable exactly when a case points at it."""
    content = Content.model_validate(minimal_content())

    assert content.playable_diagnosis_ids == {"wobblia-testii"}


def test_leak_terms_cover_name_genus_disease_and_aliases() -> None:
    """Every way of naming the parasite counts as giving the answer away."""
    content = Content.model_validate(minimal_content())

    assert content.diagnoses_by_id["wobblia-testii"].leak_terms == {
        "wobblia testii",
        "wobblia",
        "wobbliasis",
        "wobble worm",
    }


def test_result_for_prefers_the_case_result() -> None:
    """An action the case describes returns the case's own text and illustration."""
    content = Content.model_validate(minimal_content())

    assert content.result_for("wobbly-walker", "microscopy") == ActionResult(
        text="Wiggly specks.", illustration="wiggly-speck"
    )


def test_result_for_falls_back_to_the_action_default() -> None:
    """An action the case does not mention returns the action's default result."""
    content = Content.model_validate(minimal_content())

    assert content.result_for("wobbly-walker", "abdomen") == ActionResult(text="Soft.")


@pytest.mark.parametrize(
    ("case_slug", "action_id"), [("no-such-case", "travel"), ("wobbly-walker", "no-such-action")]
)
def test_result_for_rejects_unknown_ids(case_slug: str, action_id: str) -> None:
    """Asking about a case or an action that does not exist is a programming error."""
    content = Content.model_validate(minimal_content())

    with pytest.raises(KeyError):
        content.result_for(case_slug, action_id)


def test_unknown_yaml_key_is_rejected() -> None:
    """A typo in a key must fail instead of being silently ignored."""
    data = minimal_content()
    data["actions"][0]["lable"] = "typo"

    assert "lable" in problems_of(data)


@pytest.mark.parametrize("bad_id", ["Wobblia", "wobblia_testii", "-wobblia", "wobblia--testii", ""])
def test_ids_must_be_lowercase_words_joined_by_hyphens(bad_id: str) -> None:
    """Identifiers follow one format so they are safe in URLs and file names."""
    data = minimal_content()
    data["diagnoses"][1]["id"] = bad_id

    problems_of(data)


@pytest.mark.parametrize(
    ("section", "key", "expected"),
    [
        ("diagnoses", "id", "duplicate diagnosis id 'wobblia-testii'"),
        ("actions", "id", "duplicate action id 'travel'"),
        ("treatments", "id", "duplicate treatment id 'pill-a'"),
        ("cases", "slug", "duplicate case slug 'wobbly-walker'"),
    ],
)
def test_duplicate_ids_are_rejected(section: str, key: str, expected: str) -> None:
    """Two entries with the same id would make every lookup ambiguous."""
    data = minimal_content()
    data[section].append(dict(data[section][0]))

    assert expected in problems_of(data)


def test_case_must_point_at_a_known_diagnosis() -> None:
    """A case whose answer is not in the selector could never be won."""
    data = minimal_content()
    data["cases"][0]["diagnosis"] = "missing-parasite"

    assert "unknown diagnosis 'missing-parasite'" in problems_of(data)


def test_case_results_must_use_known_actions() -> None:
    """A result for an action that has no card could never be seen."""
    data = minimal_content()
    data["cases"][0]["results"]["x-ray"] = {"text": "Bones."}

    assert "unknown action 'x-ray'" in problems_of(data)


def test_case_treatments_must_exist() -> None:
    """Every treatment option must be a card in the treatment catalog."""
    data = minimal_content()
    data["cases"][0]["treatment"]["options"][3] = "pill-z"

    assert "unknown treatment 'pill-z'" in problems_of(data)


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["pill-a", "pill-b", "pill-c"], "exactly 4 treatment options"),
        (["pill-a", "pill-b", "pill-c", "pill-d", "pill-e"], "exactly 4 treatment options"),
        (["pill-a", "pill-b", "pill-c", "pill-c"], "must all be different"),
        (["pill-b", "pill-c", "pill-d", "pill-e"], "is not one of the options"),
    ],
)
def test_treatment_options_must_be_four_different_cards_including_the_right_one(
    options: list[str], expected: str
) -> None:
    """The treatment step always shows four different cards, one of them correct."""
    data = minimal_content()
    data["cases"][0]["treatment"]["options"] = options

    assert expected in problems_of(data)


def test_only_lab_actions_may_name_the_organism() -> None:
    """Interview and exam cards describe; they never name the parasite."""
    data = minimal_content()
    data["actions"][0]["names_organism"] = True

    assert "only lab actions may set names_organism" in problems_of(data)


def test_only_lab_results_may_have_an_illustration() -> None:
    """Illustrations are microscope views, so they belong to lab results."""
    data = minimal_content()
    data["cases"][0]["results"]["travel"]["illustration"] = "swamp-map"

    assert "only lab results may have an illustration ('travel')" in problems_of(data)


@pytest.mark.parametrize(
    ("leak", "term"),
    [
        ("Had Wobblia testii before.", "wobblia testii"),
        ("The doctor mentioned WOBBLIASIS.", "wobbliasis"),
        ("A friend had the wobble worm.", "wobble worm"),
        ("Something about wobblia.", "wobblia"),
    ],
)
def test_interview_result_may_not_name_the_parasite(leak: str, term: str) -> None:
    """The name, genus, disease and aliases are all caught, whatever the letter case."""
    data = minimal_content()
    data["cases"][0]["results"]["travel"]["text"] = leak

    assert f"result 'travel' gives the answer away with '{term}'" in problems_of(data)


def test_describing_lab_result_may_not_name_the_parasite() -> None:
    """A microscopy result describes what is seen and leaves the naming to the player."""
    data = minimal_content()
    data["cases"][0]["results"]["microscopy"]["text"] = "Wobblia seen."

    assert "result 'microscopy' gives the answer away" in problems_of(data)


def test_organism_specific_lab_result_may_name_the_parasite() -> None:
    """The baseline case names the parasite in its antigen result, and that is allowed."""
    content = Content.model_validate(minimal_content())

    assert "Wobblia" in content.result_for("wobbly-walker", "wobblia-antigen").text


@pytest.mark.parametrize(
    ("change", "place"),
    [
        (lambda case: case.update(slug="wobblia-case"), "slug"),
        (lambda case: case["patient"].update(name="Wobblia Smith"), "patient name"),
        (lambda case: case["patient"].update(voice="Talks about wobbliasis."), "patient voice"),
        (lambda case: case["intake"].append("Probably wobble worm."), "intake fact 2"),
        (
            lambda case: case["results"]["microscopy"].update(illustration="wobblia-testii-egg"),
            "illustration of 'microscopy'",
        ),
    ],
)
def test_nothing_else_the_player_sees_may_name_the_parasite(change: Any, place: str) -> None:
    """The slug, the patient, the intake and illustration names are checked too."""
    data = minimal_content()
    change(data["cases"][0])

    assert f"{place} gives the answer away" in problems_of(data)


def test_cross_file_problems_are_reported_together() -> None:
    """A content author sees every broken cross-file rule in one run, not one per run."""
    data = minimal_content()
    data["cases"][0]["diagnosis"] = "missing-parasite"
    data["cases"][0]["results"]["x-ray"] = {"text": "Bones."}

    problems = problems_of(data)

    assert "unknown diagnosis 'missing-parasite'" in problems
    assert "unknown action 'x-ray'" in problems
