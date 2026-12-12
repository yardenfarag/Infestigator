"""Tests for the diagnosis selector's search, against the real diagnosis catalog."""

import pytest
from game.content import Content
from game.content.search import (
    MAX_RESULTS,
    MIN_QUERY_LENGTH,
    QueryTooShortError,
    search_diagnoses,
)


def ids(content: Content, query: str) -> list[str]:
    """Return the ids a search finds, in order."""
    return [diagnosis.id for diagnosis in search_diagnoses(content, query)]


def test_three_letters_of_the_scientific_name_find_the_diagnosis(content: Content) -> None:
    """The start of the scientific name is enough, and name matches come first."""
    assert ids(content, "gia")[0] == "giardia-duodenalis"


@pytest.mark.parametrize("query", ["GIA", "  gia  ", "Gia"])
def test_search_ignores_case_and_surrounding_spaces(content: Content, query: str) -> None:
    """Typing style does not matter."""
    assert ids(content, query) == ids(content, "gia")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("pinworm", "enterobius-vermicularis"),  # a common name
        ("lamblia", "giardia-duodenalis"),  # the second word of an older scientific name
        ("malaria", "plasmodium-falciparum"),  # the disease
        ("beaver", "giardia-duodenalis"),  # the first word of an alias
        ("kala", "leishmania-donovani"),  # a hyphenated alias
        ("azar", "leishmania-donovani"),  # the part after the hyphen
    ],
)
def test_disease_names_and_aliases_are_searched(
    content: Content, query: str, expected: str
) -> None:
    """Any word of any name the diagnosis goes by can be used to find it."""
    assert expected in ids(content, query)


def test_a_query_may_span_words(content: Content) -> None:
    """Typing on past the first word narrows the list."""
    assert ids(content, "plasmodium f") == ["plasmodium-falciparum"]


def test_both_malaria_species_are_listed(content: Content) -> None:
    """The disease name alone does not settle the species: the player still has to choose."""
    assert ids(content, "mal") == ["brugia-malayi", "plasmodium-falciparum", "plasmodium-vivax"]


@pytest.mark.parametrize("query", ["sis", "ias", "orm", "osis"])
def test_word_endings_find_nothing(content: Content, query: str) -> None:
    """Common endings would list most of the catalog, so only the start of a word matches."""
    assert ids(content, query) == []


@pytest.mark.parametrize("query", ["", "g", "gi", "  gi  ", "g  "])
def test_fewer_than_three_letters_is_refused(content: Content, query: str) -> None:
    """The three-letter rule is enforced by the search itself, not by the screen."""
    with pytest.raises(QueryTooShortError):
        search_diagnoses(content, query)


def test_no_three_letter_search_is_cut_short(content: Content) -> None:
    """No three-letter search has more matches than the result limit.

    If one did, the right answer could be among the entries that were cut off, and the player
    could not select it.
    """
    starts = {
        word[:MIN_QUERY_LENGTH]
        for diagnosis in content.diagnoses
        for name in diagnosis.names
        for word in name.casefold().replace("-", " ").split()
        if len(word) >= MIN_QUERY_LENGTH
    }

    for start in sorted(starts):
        assert len(search_diagnoses(content, start)) < MAX_RESULTS, start
