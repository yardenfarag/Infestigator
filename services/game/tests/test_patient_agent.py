"""The patient agent, with a scripted model in place of a real one."""

import asyncio

import pytest
from game.agents.deadline import Deadline
from game.agents.guardrails import Guardrails
from game.agents.patient import ATTEMPTS, PatientAgent, PatientLine, plain_facts
from game.content import Case, Content, Diagnosis
from game.llm.models import ModelChoice
from game.llm.scripted import (
    COMPLETION_TOKENS,
    PROMPT_TOKENS,
    ScriptedLlm,
    Slow,
    cut_off_reply,
    failure,
    text_reply,
)

CHOICE = ModelChoice(model="test/model", max_tokens=160, temperature=0.8, reasoning_effort="none")
QUESTION = "Eaten or drunk anything adventurous?"
FACTS = ["Drank straight from a mountain stream for two days."]
CLEAN = "Well, doc, I drank straight from a stream for two days. Rookie hiking mistake!"
LEAKY = "I bet it's giardia from that stream!"


@pytest.fixture(scope="module")
def case(content: Content) -> Case:
    """The Giardia case."""
    return content.cases_by_slug["stream-water-camper"]


@pytest.fixture(scope="module")
def diagnosis(content: Content, case: Case) -> Diagnosis:
    """The Giardia case's diagnosis."""
    return content.diagnoses_by_id[case.diagnosis]


def speak(
    llm: ScriptedLlm, content: Content, case: Case, diagnosis: Diagnosis, *, seconds: float = 5.0
) -> PatientLine:
    """Run the agent once against a scripted model, with ``seconds`` until the deadline."""
    agent = PatientAgent(llm, Guardrails(content), CHOICE)
    return asyncio.run(agent.speak(case, diagnosis, QUESTION, FACTS, Deadline(seconds)))


def test_a_clean_reply_is_used(content: Content, case: Case, diagnosis: Diagnosis) -> None:
    """One call, and the model's words reach the player."""
    llm = ScriptedLlm(text_reply(f"  {CLEAN}\n"))

    line = speak(llm, content, case, diagnosis)

    assert (line.text, line.from_model) == (CLEAN, True)
    assert [call.outcome for call in line.calls] == ["ok"]
    assert line.calls[0].tokens == PROMPT_TOKENS + COMPLETION_TOKENS
    assert (line.calls[0].agent, line.calls[0].model) == ("patient", "test/model")


def test_the_model_is_called_as_configured(
    content: Content, case: Case, diagnosis: Diagnosis
) -> None:
    """Model, length cap, temperature and thinking come from the model choice; no tools."""
    llm = ScriptedLlm(text_reply(CLEAN))

    speak(llm, content, case, diagnosis)

    request = llm.requests[0]
    assert (request["model"], request["max_tokens"], request["temperature"]) == (
        "test/model",
        160,
        0.8,
    )
    assert request["tools"] is None
    assert request["reasoning_effort"] == "none"


def test_the_model_gets_the_patient_the_facts_and_the_question(
    content: Content, case: Case, diagnosis: Diagnosis
) -> None:
    """The system message describes the person; the user message carries facts and question."""
    llm = ScriptedLlm(text_reply(CLEAN))

    speak(llm, content, case, diagnosis)

    system, user = llm.requests[0]["messages"]
    assert system["role"] == "system"
    assert "Robin Brook" in system["content"]
    assert "29-year-old" in system["content"]
    assert user["role"] == "user"
    assert user["content"] == (
        f"FACTS:\n- {FACTS[0]}\n\n<doctor_question>\n{QUESTION}\n</doctor_question>"
    )


def test_the_model_is_never_told_the_diagnosis(content: Content) -> None:
    """For every case: no name of the diagnosis and no case slug is in what the model is sent.

    This is the first line of defence. A model cannot give away what it was never told.
    """
    for case in content.cases:
        diagnosis = content.diagnoses_by_id[case.diagnosis]
        llm = ScriptedLlm(text_reply(CLEAN))
        facts = [content.result_for(case.slug, "symptoms").text]
        agent = PatientAgent(llm, Guardrails(content), CHOICE)

        asyncio.run(agent.speak(case, diagnosis, QUESTION, facts, Deadline(5.0)))

        sent = llm.sent_text.casefold()
        assert case.slug not in sent
        assert [term for term in diagnosis.leak_terms if term in sent] == []


def test_a_leaking_reply_is_retried_once(
    content: Content, case: Case, diagnosis: Diagnosis
) -> None:
    """A reply that names the parasite is thrown away and the model is asked again."""
    llm = ScriptedLlm(text_reply(LEAKY), text_reply(CLEAN))

    line = speak(llm, content, case, diagnosis)

    assert (line.text, line.from_model) == (CLEAN, True)
    assert [call.outcome for call in line.calls] == ["leak", "ok"]


def test_the_retry_does_not_repeat_the_blocked_reply(
    content: Content, case: Case, diagnosis: Diagnosis
) -> None:
    """The second request holds the original two messages and a note, not the leaked text."""
    llm = ScriptedLlm(text_reply(LEAKY), text_reply(CLEAN))

    speak(llm, content, case, diagnosis)

    first, second = (request["messages"] for request in llm.requests)
    assert second[:2] == first
    assert len(second) == 3
    assert second[2]["role"] == "user"
    assert "giardia" not in str(second).casefold()


def test_two_leaking_replies_fall_back_to_the_plain_facts(
    content: Content, case: Case, diagnosis: Diagnosis
) -> None:
    """After the retry fails too, the player gets the case text. There is no third call."""
    llm = ScriptedLlm(text_reply(LEAKY), text_reply("Giardiasis, surely."))

    line = speak(llm, content, case, diagnosis)

    assert (line.text, line.from_model) == (FACTS[0], False)
    assert [call.outcome for call in line.calls] == ["leak", "leak"]
    assert len(llm.requests) == ATTEMPTS == 2


@pytest.mark.parametrize("bad", [None, "", "   ", "word " * 200])
def test_an_empty_or_overlong_reply_is_retried(
    content: Content, case: Case, diagnosis: Diagnosis, bad: str | None
) -> None:
    """A reply that fails validation is handled like a leak: one retry."""
    llm = ScriptedLlm(text_reply(bad), text_reply(CLEAN))

    line = speak(llm, content, case, diagnosis)

    assert line.text == CLEAN
    assert [call.outcome for call in line.calls] == ["invalid", "ok"]


@pytest.mark.parametrize("cut_off", ["I work from home, and I spend some", None])
def test_a_reply_cut_off_by_the_token_limit_is_retried(
    content: Content, case: Case, diagnosis: Diagnosis, cut_off: str | None
) -> None:
    """A reply that stops mid-sentence, or is empty because the model only thought, is not shown.

    Found by the model evaluation: some models spend the whole token allowance on thinking.
    """
    llm = ScriptedLlm(cut_off_reply(cut_off), text_reply(CLEAN))

    line = speak(llm, content, case, diagnosis)

    assert line.text == CLEAN
    assert [call.outcome for call in line.calls] == ["truncated", "ok"]


def test_a_failed_call_falls_back_at_once(
    content: Content, case: Case, diagnosis: Diagnosis
) -> None:
    """When the model cannot be reached the player gets the plain facts, without a second try.

    A timeout has already cost the player the full wait; a retry would double it.
    """
    llm = ScriptedLlm(failure("timed out"))

    line = speak(llm, content, case, diagnosis)

    assert (line.text, line.from_model) == (FACTS[0], False)
    assert [(call.outcome, call.tokens) for call in line.calls] == [("error", 0)]
    assert len(llm.requests) == 1


def test_a_failed_retry_falls_back(content: Content, case: Case, diagnosis: Diagnosis) -> None:
    """A leak followed by a failed call ends in the plain facts, and both calls are recorded."""
    llm = ScriptedLlm(text_reply(LEAKY), failure())

    line = speak(llm, content, case, diagnosis)

    assert (line.text, line.from_model) == (FACTS[0], False)
    assert [call.outcome for call in line.calls] == ["leak", "error"]


def test_plain_facts_joins_the_facts() -> None:
    """The fallback is the facts as written, one after the other."""
    assert plain_facts(["No fever.", "No chills."]) == "No fever. No chills."


def test_a_reply_that_comes_too_late_falls_back(
    content: Content, case: Case, diagnosis: Diagnosis
) -> None:
    """When the deadline passes mid-call the player gets the plain facts, without more waiting."""
    llm = ScriptedLlm(Slow(text_reply(CLEAN), seconds=5.0))

    line = speak(llm, content, case, diagnosis, seconds=0.05)

    assert (line.text, line.from_model) == (FACTS[0], False)
    assert [call.outcome for call in line.calls] == ["error"]
