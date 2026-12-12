"""Tests that the real files under ``content/`` load and match what was agreed.

These fail when someone edits a content file in a way that breaks a rule or an agreed number.
"""

from pathlib import Path

import pytest
from game.content import ActionKind, Content, load_content

CONTENT_DIR = Path(__file__).resolve().parents[3] / "content"

AGREED_DIAGNOSIS_COUNT = 50
"""Decided in docs/decisions.md: the selector holds 50 parasites."""

AGREED_PLAYABLE = {
    "giardia-duodenalis",
    "toxoplasma-gondii",
    "plasmodium-falciparum",
    "ascaris-lumbricoides",
    "enterobius-vermicularis",
}
"""Decided in docs/decisions.md: these five are playable at launch."""


@pytest.fixture(scope="module")
def content() -> Content:
    """Load the real content once for all tests in this file."""
    return load_content(CONTENT_DIR)


def test_selector_holds_the_agreed_number_of_diagnoses(content: Content) -> None:
    """The diagnosis catalog has the agreed 50 entries."""
    assert len(content.diagnoses) == AGREED_DIAGNOSIS_COUNT


def test_the_agreed_five_parasites_are_playable(content: Content) -> None:
    """Exactly the agreed five parasites have a case."""
    assert content.playable_diagnosis_ids == AGREED_PLAYABLE


def test_every_action_kind_has_cards(content: Content) -> None:
    """The player can always choose between interviewing, examining and testing."""
    kinds = {action.kind for action in content.actions}

    assert kinds == set(ActionKind)


def test_scientific_names_are_unique(content: Content) -> None:
    """Two selector entries with the same name would be indistinguishable to the player."""
    names = [diagnosis.name.casefold() for diagnosis in content.diagnoses]

    assert len(names) == len(set(names))


def test_every_case_has_a_describing_lab_result(content: Content) -> None:
    """Each case has at least one lab result of its own that does not name the organism.

    Lab work should always add a clue to the case, even when only an organism-specific test
    can confirm the diagnosis.
    """
    for case in content.cases:
        describing = [
            action_id
            for action_id in case.results
            if content.actions_by_id[action_id].kind is ActionKind.LAB
            and not content.actions_by_id[action_id].names_organism
        ]
        assert describing, f"case '{case.slug}' has no describing lab result"
