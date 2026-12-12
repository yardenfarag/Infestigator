"""Where lab results come from.

For now a lab card answers straight from the case file. In step 3 a lab order will travel through
RabbitMQ to the lab service and the result will come back later. ``LabResults`` is the one place
the rest of the game service asks for a lab result, so that change stays in this file's
neighborhood.
"""

from typing import Protocol

from game.content import ActionResult, Content


class LabResults(Protocol):
    """Anything that can say what a lab test shows for a case.

    A ``Protocol`` describes a shape: any class with a matching ``result`` method counts, with no
    inheritance needed. Python's version of a TypeScript interface.
    """

    def result(self, case_slug: str, action_id: str) -> ActionResult:
        """Return what the lab test ``action_id`` shows in the case ``case_slug``."""
        ...


class CaseFileLabResults:
    """Lab results read directly from the case file."""

    def __init__(self, content: Content) -> None:
        """Keep the content to read results from."""
        self._content = content

    def result(self, case_slug: str, action_id: str) -> ActionResult:
        """Return the case's result for the test, or the test's default result."""
        return self._content.result_for(case_slug, action_id)
