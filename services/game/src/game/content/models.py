"""Models for the game's content files, and the rules that content must follow.

The content lives in four YAML files under ``content/``: the diagnosis catalog, the action
catalog, the treatment catalog and the cases. These models are the only definition of their
shape. ``Content`` holds all four and checks the rules that span files, for example that a case
points at a diagnosis that exists and never gives the answer away.

Everything here is pure: no files are read and nothing is logged. ``loader.py`` reads the files.
"""

from collections.abc import Iterable
from enum import StrEnum
from functools import cached_property
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

TREATMENT_OPTION_COUNT: Final = 4
"""How many treatment cards a case offers after a correct diagnosis."""

ContentId = Annotated[
    str, StringConstraints(pattern=r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", max_length=64)
]
"""An identifier in the content files: lowercase words joined by hyphens."""

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
"""A piece of text that may not be empty."""


class ContentModel(BaseModel):
    """Base for every content model: read-only, and unknown keys are an error.

    Rejecting unknown keys means a typo in a YAML key fails loudly instead of being ignored.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")


class Diagnosis(ContentModel):
    """One entry of the diagnosis selector."""

    id: ContentId
    name: Text
    disease: Text
    aliases: tuple[Text, ...] = ()

    @property
    def genus(self) -> str:
        """Return the first word of the scientific name, for example ``Giardia``."""
        return self.name.split()[0]

    @property
    def names(self) -> tuple[str, ...]:
        """Return everything this diagnosis is called: scientific name, disease and aliases."""
        return (self.name, self.disease, *self.aliases)

    @cached_property
    def leak_terms(self) -> frozenset[str]:
        """Return every lowercase term that would give this diagnosis away.

        The same set is used to check the case files here and, later, to filter what the patient
        agent says, so the two can never disagree.
        """
        return frozenset(term.casefold() for term in (*self.names, self.genus))


class ActionKind(StrEnum):
    """The three kinds of action card."""

    INTERVIEW = "interview"
    EXAM = "exam"
    LAB = "lab"


class Action(ContentModel):
    """One action card: a question to the patient, a physical exam or a lab test."""

    id: ContentId
    kind: ActionKind
    label: Text
    default_result: Text
    names_organism: bool = False

    @model_validator(mode="after")
    def _only_lab_tests_name_the_organism(self) -> Self:
        """Reject ``names_organism`` on interview and exam cards."""
        if self.names_organism and self.kind is not ActionKind.LAB:
            raise ValueError(f"action '{self.id}': only lab actions may set names_organism")
        return self


class Treatment(ContentModel):
    """One treatment card."""

    id: ContentId
    label: Text
    blurb: Text


class Sex(StrEnum):
    """Administrative sex of a synthetic patient, as HL7 writes it."""

    FEMALE = "F"
    MALE = "M"


class Patient(ContentModel):
    """The made-up person of a case."""

    name: Text
    age: int = Field(ge=0, le=120)
    sex: Sex
    voice: Text


class ActionResult(ContentModel):
    """What one action reveals in one case."""

    text: Text
    illustration: ContentId | None = None


class TreatmentChoice(ContentModel):
    """The treatment cards a case offers and which one is right."""

    options: tuple[ContentId, ...]
    correct: ContentId
    note: Text

    @model_validator(mode="after")
    def _options_are_consistent(self) -> Self:
        """Require exactly four different options, one of them the correct one."""
        if len(self.options) != TREATMENT_OPTION_COUNT:
            raise ValueError(f"a case needs exactly {TREATMENT_OPTION_COUNT} treatment options")
        if len(set(self.options)) != len(self.options):
            raise ValueError("treatment options must all be different")
        if self.correct not in self.options:
            raise ValueError(f"correct treatment '{self.correct}' is not one of the options")
        return self


class Lesson(ContentModel):
    """What the player learns when the game ends."""

    headline: Text
    how_you_get_it: Text
    what_it_does: Text
    how_to_avoid_it: Text
    fun_fact: Text


class Case(ContentModel):
    """One playable mystery."""

    slug: ContentId
    diagnosis: ContentId
    patient: Patient
    intake: tuple[Text, ...] = Field(min_length=1)
    results: dict[ContentId, ActionResult]
    treatment: TreatmentChoice
    lesson: Lesson


class Content(ContentModel):
    """All game content, checked as a whole."""

    diagnoses: tuple[Diagnosis, ...]
    actions: tuple[Action, ...]
    treatments: tuple[Treatment, ...]
    cases: tuple[Case, ...]

    @model_validator(mode="after")
    def _files_agree_with_each_other(self) -> Self:
        """Check every rule that spans more than one entry, and report those problems together.

        Pydantic runs this only after every single entry has the right shape, so a shape mistake
        (a missing key, three treatment options) is reported first, on its own.
        """
        problems = [
            *_duplicates("diagnosis id", (d.id for d in self.diagnoses)),
            *_duplicates("action id", (a.id for a in self.actions)),
            *_duplicates("treatment id", (t.id for t in self.treatments)),
            *_duplicates("case slug", (c.slug for c in self.cases)),
        ]
        for case in self.cases:
            problems.extend(_reference_problems(case, self))
            problems.extend(_leak_problems(case, self))
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @cached_property
    def diagnoses_by_id(self) -> dict[str, Diagnosis]:
        """Return the diagnoses keyed by id."""
        return {diagnosis.id: diagnosis for diagnosis in self.diagnoses}

    @cached_property
    def actions_by_id(self) -> dict[str, Action]:
        """Return the action cards keyed by id."""
        return {action.id: action for action in self.actions}

    @cached_property
    def treatments_by_id(self) -> dict[str, Treatment]:
        """Return the treatment cards keyed by id."""
        return {treatment.id: treatment for treatment in self.treatments}

    @cached_property
    def cases_by_slug(self) -> dict[str, Case]:
        """Return the cases keyed by slug."""
        return {case.slug: case for case in self.cases}

    @cached_property
    def playable_diagnosis_ids(self) -> frozenset[str]:
        """Return the ids of diagnoses that have at least one case.

        "Playable" is derived from the cases so it cannot drift from them.
        """
        return frozenset(case.diagnosis for case in self.cases)

    def result_for(self, case_slug: str, action_id: str) -> ActionResult:
        """Return what an action reveals in a case.

        The case's own result wins. An action the case does not mention gives the action's
        default result.

        Raises:
            KeyError: The case or the action does not exist.
        """
        case = self.cases_by_slug[case_slug]
        action = self.actions_by_id[action_id]
        return case.results.get(action_id) or ActionResult(text=action.default_result)


def _duplicates(what: str, ids: Iterable[str]) -> list[str]:
    """Return one problem line for each id that appears more than once."""
    seen: set[str] = set()
    repeated: set[str] = set()
    for item in ids:
        (repeated if item in seen else seen).add(item)
    return [f"duplicate {what} '{item}'" for item in sorted(repeated)]


def _reference_problems(case: Case, content: Content) -> list[str]:
    """Return problems with ids in a case that point at nothing, or at the wrong kind of thing."""
    where = f"case '{case.slug}'"
    problems: list[str] = []

    if case.diagnosis not in content.diagnoses_by_id:
        problems.append(f"{where}: unknown diagnosis '{case.diagnosis}'")
    for action_id, result in case.results.items():
        action = content.actions_by_id.get(action_id)
        if action is None:
            problems.append(f"{where}: unknown action '{action_id}'")
        elif result.illustration is not None and action.kind is not ActionKind.LAB:
            problems.append(f"{where}: only lab results may have an illustration ('{action_id}')")
    problems.extend(
        f"{where}: unknown treatment '{option}'"
        for option in case.treatment.options
        if option not in content.treatments_by_id
    )
    return problems


def _leak_problems(case: Case, content: Content) -> list[str]:
    """Return problems where a case shows the answer to the player before the game ends.

    Checked: the slug, the patient's name and voice, the intake facts, the illustration names,
    and every result except those of lab tests that are allowed to name the organism.
    """
    diagnosis = content.diagnoses_by_id.get(case.diagnosis)
    if diagnosis is None:
        return []  # already reported as an unknown diagnosis
    may_name = {action.id for action in content.actions if action.names_organism}

    visible: list[tuple[str, str]] = [
        ("slug", case.slug.replace("-", " ")),
        ("patient name", case.patient.name),
        ("patient voice", case.patient.voice),
        *((f"intake fact {number}", fact) for number, fact in enumerate(case.intake, start=1)),
    ]
    for action_id, result in case.results.items():
        if action_id not in may_name:
            visible.append((f"result '{action_id}'", result.text))
        if result.illustration is not None:
            visible.append(
                (f"illustration of '{action_id}'", result.illustration.replace("-", " "))
            )

    return [
        f"case '{case.slug}': {place} gives the answer away with '{term}'"
        for place, text in visible
        for term in sorted(diagnosis.leak_terms)
        if term in text.casefold()
    ]
