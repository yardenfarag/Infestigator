"""The one door between the game and its agents.

The use cases in ``service.py`` ask the narrator two things: "say this fact as the patient" and
"answer this typed question". The narrator decides whether a model may be called at all (is
there a key, is the session within its token budget), runs the agents, and records every call.

Every model call is logged and stored with its tokens and price, also when the move it was made
for is refused afterwards. The token budget is the sum of those records.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import structlog

from game.agents.deadline import Deadline
from game.agents.game_master import GameMasterAgent, RoutingFailedError
from game.agents.guardrails import REFUSAL_LINES, Guardrails, Refusal
from game.agents.patient import PatientAgent, plain_facts
from game.content import Content
from game.domain import BudgetExhaustedError, GameSession, LlmCall, LlmUnavailableError
from game.store import SessionStore

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class QuestionAnswer:
    """The patient's answer to a typed question.

    Attributes:
        text: What the patient says.
        topics: The interview topics the answer drew on. Empty when refused.
        refusal: Why the question was not answered with facts, or ``None``.
    """

    text: str
    topics: tuple[str, ...]
    refusal: Refusal | None


class Narrator:
    """Runs the agents for the game service, within the limits set for a session."""

    def __init__(
        self,
        content: Content,
        store: SessionStore,
        guardrails: Guardrails,
        token_budget: int,
        deadline_seconds: float,
        patient: PatientAgent | None,
        game_master: GameMasterAgent | None,
    ) -> None:
        """Wire the narrator.

        Args:
            content: The game content, for facts and patients.
            store: Where model calls are recorded and token use is read from.
            guardrails: The input check for typed questions.
            token_budget: Most tokens one session may use across all model calls.
            deadline_seconds: Longest time one card or question may wait for models in total.
            patient: The patient agent, or ``None`` when no API key is configured.
            game_master: The game-master agent, or ``None`` when no API key is configured.
        """
        self._content = content
        self._store = store
        self._guardrails = guardrails
        self._token_budget = token_budget
        self._deadline_seconds = deadline_seconds
        self._patient = patient
        self._game_master = game_master

    async def patient_line(
        self,
        session: GameSession,
        question: str,
        facts: Sequence[str],
        deadline: Deadline | None = None,
    ) -> str:
        """Return the facts in the patient's own words, or as plain facts when no model is used.

        No model is used when no API key is configured or the session has spent its token
        budget. Cards keep working either way.

        Args:
            session: The game being played.
            question: What the doctor asked: a card's label or a typed question.
            facts: The plain facts that answer it.
            deadline: The time limit to work within. A card leaves it out and gets a fresh one;
                a typed question passes on what is left of its own after routing.

        Raises:
            BoundaryError: The database call failed.
        """
        if self._patient is None or await self._over_budget(session):
            return plain_facts(facts)
        case = self._content.cases_by_slug[session.case_slug]
        diagnosis = self._content.diagnoses_by_id[case.diagnosis]
        line = await self._patient.speak(
            case, diagnosis, question, facts, deadline or Deadline(self._deadline_seconds)
        )
        await self._record(session, line.calls)
        return line.text

    async def answer_question(self, session: GameSession, question: str) -> QuestionAnswer:
        """Answer a typed question as the patient, or refuse it in character.

        The question passes the pattern screen, then the game-master, then (for the facts it
        chose) the patient agent with its output check.

        Raises:
            LlmUnavailableError: No API key is configured, or the game-master's model call
                failed or ran out of time. Nothing was decided, so the player may ask again.
            BudgetExhaustedError: The session has spent its token budget.
            BoundaryError: The database call failed.
        """
        screened = self._guardrails.screen(question)
        if screened is not None:
            log.info("question_refused", reason=screened.value, by="screen")
            return QuestionAnswer(REFUSAL_LINES[screened], (), screened)

        if self._game_master is None:
            raise LlmUnavailableError("no API key is configured")
        if await self._over_budget(session):
            raise BudgetExhaustedError(str(session.id))

        # One clock for the whole question: routing and the patient's reply share it.
        deadline = Deadline(self._deadline_seconds)
        try:
            routing = await self._game_master.route(question, deadline)
        except RoutingFailedError as exc:
            await self._record(session, exc.calls)
            raise LlmUnavailableError("the game-master did not answer") from exc
        await self._record(session, routing.calls)

        if routing.refusal is not None:
            log.info("question_refused", reason=routing.refusal.value, by="game_master")
            return QuestionAnswer(REFUSAL_LINES[routing.refusal], (), routing.refusal)

        facts = [
            self._content.result_for(session.case_slug, topic).text for topic in routing.topics
        ]
        text = await self.patient_line(session, question, facts, deadline)
        return QuestionAnswer(text, routing.topics, None)

    async def _over_budget(self, session: GameSession) -> bool:
        """Return whether the session has used up its tokens."""
        spent = await self._store.tokens_spent(session.id)
        if spent >= self._token_budget:
            log.warning("token_budget_exhausted", session_id=str(session.id), spent=spent)
            return True
        return False

    async def _record(self, session: GameSession, calls: Sequence[LlmCall]) -> None:
        """Log and store model calls, so cost is visible per call and per session."""
        for call in calls:
            log.info(
                "llm_call",
                session_id=str(session.id),
                agent=call.agent,
                model=call.model,
                prompt_tokens=call.prompt_tokens,
                completion_tokens=call.completion_tokens,
                cost_usd=call.cost_usd,
                latency_ms=call.latency_ms,
                outcome=call.outcome,
            )
        if calls:
            await self._store.record_llm_calls(session.id, calls)
