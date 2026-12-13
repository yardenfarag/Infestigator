"""The diagnosis selector's search: find diagnoses by the first letters of any word in a name.

The player has to type at least three letters before anything is listed. The rule is enforced
here, on the server, so a browser cannot ask for the whole list and win by elimination.
"""

from typing import Final

from game.content.models import Content, Diagnosis

MIN_QUERY_LENGTH: Final = 3
"""Fewest characters a search needs."""

MAX_RESULTS: Final = 10
"""Most diagnoses one search returns."""


class QueryTooShortError(ValueError):
    """The search text has fewer than ``MIN_QUERY_LENGTH`` characters."""


def search_diagnoses(content: Content, query: str) -> list[Diagnosis]:
    """Return the diagnoses with a word that starts with the query, best matches first.

    The scientific name, the disease name and the aliases are all searched, ignoring letter
    case. Only the start of a word matches: "gia" finds Giardia, but "sis" does not find every
    disease ending in "-sis". Without that, a three-letter ending would list most of the catalog.

    Diagnoses whose scientific name starts with the query come first, then the rest, each group
    in alphabetical order.

    Raises:
        QueryTooShortError: The query is shorter than ``MIN_QUERY_LENGTH`` once spaces around it
            are removed.
    """
    needle = " ".join(query.casefold().split())
    if len(needle) < MIN_QUERY_LENGTH:
        raise QueryTooShortError(f"Type at least {MIN_QUERY_LENGTH} letters to search.")

    matches = [
        diagnosis
        for diagnosis in content.diagnoses
        if any(_starts_a_word(needle, name.casefold()) for name in diagnosis.names)
    ]
    matches.sort(key=lambda d: (not d.name.casefold().startswith(needle), d.name.casefold()))
    return matches[:MAX_RESULTS]


def _starts_a_word(needle: str, text: str) -> bool:
    """Return whether the needle appears in the text at the start of a word.

    A word starts at the beginning of the text, after a space or after a hyphen. The needle may
    run across several words, so "giardia lam" matches "giardia lamblia".
    """
    start = text.find(needle)
    while start != -1:
        if start == 0 or text[start - 1] in " -":
            return True
        start = text.find(needle, start + 1)
    return False
