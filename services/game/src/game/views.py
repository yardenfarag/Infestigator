"""What the game service sends to the player, and how it is built from a stored session.

These models are the service's public JSON. Building them in one place makes the most important
rule easy to check: nothing here reveals the diagnosis before the game has ended.
"""

from collections.abc import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from game import rules
from game.content import ActionKind, Content, Diagnosis, Sex
from game.domain import GameSession, MoveKind
from game.rules import MAX_ROUNDS, GameState, GameStatus, RuleViolationError


class View(BaseModel):
    """Base for response models: read-only once built."""

    model_config = ConfigDict(frozen=True)


class PatientView(View):
    """The patient, as shown at the top of the screen."""

    name: str
    age: int
    sex: Sex


class CardView(View):
    """One action card the player can play."""

    id: str
    kind: ActionKind
    label: str


class ActionMoveView(View):
    """An action card that was played, and what it revealed."""

    round: int
    action_id: str
    kind: ActionKind
    label: str
    text: str
    illustration: str | None


class QuestionMoveView(View):
    """A question the player typed, and what the patient answered."""

    round: int
    question: str
    text: str
    refused: bool


class GuessView(View):
    """A diagnosis the player guessed, and whether it was right."""

    round: int
    diagnosis_id: str
    name: str
    correct: bool


class TreatmentCardView(View):
    """One treatment card offered after a correct diagnosis."""

    id: str
    label: str
    blurb: str


class LessonView(View):
    """What the player learns at the end."""

    headline: str
    how_you_get_it: str
    what_it_does: str
    how_to_avoid_it: str
    fun_fact: str


class OutcomeView(View):
    """Everything revealed when the game is over, won or lost."""

    score: int
    diagnosis_id: str
    diagnosis_name: str
    disease: str
    chosen_treatment_id: str | None
    treatment_correct: bool | None
    right_treatment: TreatmentCardView
    treatment_note: str
    lesson: LessonView


class SessionView(View):
    """The whole game as the player may see it right now."""

    session_id: UUID
    status: GameStatus
    round: int
    max_rounds: int
    wrong_guesses: int
    can_play_action: bool
    can_guess: bool
    patient: PatientView
    intake: tuple[str, ...]
    cards: tuple[CardView, ...]
    actions: tuple[ActionMoveView, ...]
    questions: tuple[QuestionMoveView, ...]
    guesses: tuple[GuessView, ...]
    treatment_cards: tuple[TreatmentCardView, ...] | None
    outcome: OutcomeView | None


class StartedView(View):
    """The answer to starting a game: the session and the token that controls it."""

    token: str
    session: SessionView


class DiagnosisView(View):
    """One entry of the diagnosis selector."""

    id: str
    name: str
    disease: str


def diagnosis_view(diagnosis: Diagnosis) -> DiagnosisView:
    """Build a selector entry from a diagnosis."""
    return DiagnosisView(id=diagnosis.id, name=diagnosis.name, disease=diagnosis.disease)


def session_view(content: Content, session: GameSession) -> SessionView:
    """Build what the player may see of a session.

    The treatment cards appear only at the treatment step, and the outcome (which names the
    diagnosis) only once the game has ended.
    """
    case = content.cases_by_slug[session.case_slug]
    state = session.state
    treatment_cards = (
        tuple(_treatment_card(content, option) for option in case.treatment.options)
        if state.status is GameStatus.CHOOSING_TREATMENT
        else None
    )
    return SessionView(
        session_id=session.id,
        status=state.status,
        round=state.round,
        max_rounds=MAX_ROUNDS,
        wrong_guesses=state.wrong_guesses,
        can_play_action=_allowed(lambda: rules.after_action(state)),
        can_guess=_allowed(lambda: rules.after_guess(state, correct=False)),
        patient=PatientView(name=case.patient.name, age=case.patient.age, sex=case.patient.sex),
        intake=case.intake,
        cards=tuple(CardView(id=a.id, kind=a.kind, label=a.label) for a in content.actions),
        actions=_action_moves(content, session),
        questions=_questions(session),
        guesses=_guesses(content, session),
        treatment_cards=treatment_cards,
        outcome=_outcome(content, session),
    )


def _allowed(attempt: Callable[[], GameState]) -> bool:
    """Return whether the rules allow a move, by trying it on a copy of the state.

    Asking the rules, instead of repeating their conditions here, keeps one source of truth for
    what is allowed.
    """
    try:
        attempt()
    except RuleViolationError:
        return False
    return True


def _action_moves(content: Content, session: GameSession) -> tuple[ActionMoveView, ...]:
    """List the action cards played so far, with what each revealed."""
    views = []
    for move in session.moves:
        if move.kind is not MoveKind.ACTION:
            continue
        action = content.actions_by_id[move.choice_id]
        views.append(
            ActionMoveView(
                round=move.round,
                action_id=action.id,
                kind=action.kind,
                label=action.label,
                text=move.result["text"],
                illustration=move.result.get("illustration"),
            )
        )
    return tuple(views)


def _questions(session: GameSession) -> tuple[QuestionMoveView, ...]:
    """List the typed questions asked so far, with the patient's answers."""
    return tuple(
        QuestionMoveView(
            round=move.round,
            question=move.result["question"],
            text=move.result["text"],
            refused=move.result["refusal"] is not None,
        )
        for move in session.moves
        if move.kind is MoveKind.QUESTION
    )


def _guesses(content: Content, session: GameSession) -> tuple[GuessView, ...]:
    """List the diagnosis guesses made so far."""
    return tuple(
        GuessView(
            round=move.round,
            diagnosis_id=move.choice_id,
            name=content.diagnoses_by_id[move.choice_id].name,
            correct=move.result["correct"],
        )
        for move in session.moves
        if move.kind is MoveKind.GUESS
    )


def _treatment_card(content: Content, treatment_id: str) -> TreatmentCardView:
    """Build a treatment card from the treatment catalog."""
    treatment = content.treatments_by_id[treatment_id]
    return TreatmentCardView(id=treatment.id, label=treatment.label, blurb=treatment.blurb)


def _outcome(content: Content, session: GameSession) -> OutcomeView | None:
    """Build the end-of-game reveal, or ``None`` while the game is still going."""
    if session.score is None:
        return None
    case = content.cases_by_slug[session.case_slug]
    diagnosis = content.diagnoses_by_id[case.diagnosis]
    chosen = next((m.choice_id for m in session.moves if m.kind is MoveKind.TREATMENT), None)
    return OutcomeView(
        score=session.score,
        diagnosis_id=diagnosis.id,
        diagnosis_name=diagnosis.name,
        disease=diagnosis.disease,
        chosen_treatment_id=chosen,
        treatment_correct=session.state.treatment_correct,
        right_treatment=_treatment_card(content, case.treatment.correct),
        treatment_note=case.treatment.note,
        lesson=LessonView(**case.lesson.model_dump()),
    )
