"""The game-master's tool-calling loop, with a scripted model in place of a real one."""

import asyncio

import pytest
from game.agents.deadline import Deadline
from game.agents.game_master import (
    MAX_BAD_CALLS,
    MAX_STEPS,
    MAX_TOPICS,
    GameMasterAgent,
    Routing,
    RoutingFailedError,
)
from game.agents.guardrails import Refusal
from game.content import ActionKind, Content
from game.llm.models import ModelChoice
from game.llm.scripted import ScriptedLlm, Slow, failure, text_reply, tool_reply

CHOICE = ModelChoice(model="test/model", max_tokens=200, temperature=0.0, reasoning_effort="none")
QUESTION = "Did you travel anywhere?"


def fact(topic: str) -> tuple[str, dict[str, str]]:
    """Script a ``get_patient_fact`` call."""
    return ("get_patient_fact", {"topic": topic})


def refuse(reason: str) -> tuple[str, dict[str, str]]:
    """Script a ``refuse_question`` call."""
    return ("refuse_question", {"reason": reason})


def route(
    llm: ScriptedLlm, content: Content, question: str = QUESTION, *, seconds: float = 5.0
) -> Routing:
    """Run the agent once against a scripted model, with ``seconds`` until the deadline."""
    return asyncio.run(GameMasterAgent(llm, content, CHOICE).route(question, Deadline(seconds)))


# --- What the model is offered -----------------------------------------------------------------


def test_the_tools_offer_exactly_the_interview_topics(content: Content) -> None:
    """The topic list is built from the action catalog: all interview cards, no exam or lab."""
    llm = ScriptedLlm(text_reply("DONE"))

    route(llm, content)

    tools = {tool["function"]["name"]: tool["function"] for tool in llm.requests[0]["tools"]}
    interview_ids = [a.id for a in content.actions if a.kind is ActionKind.INTERVIEW]
    assert set(tools) == {"get_patient_fact", "refuse_question"}
    assert tools["get_patient_fact"]["parameters"]["properties"]["topic"]["enum"] == interview_ids
    assert tools["refuse_question"]["parameters"]["properties"]["reason"]["enum"] == [
        reason.value for reason in Refusal
    ]


def test_the_model_is_called_as_configured(content: Content) -> None:
    """Model, length cap, temperature and thinking come from the model choice."""
    llm = ScriptedLlm(text_reply("DONE"))

    route(llm, content)

    request = llm.requests[0]
    assert (request["model"], request["max_tokens"]) == ("test/model", 200)
    assert (request["temperature"], request["reasoning_effort"]) == (0.0, "none")


def test_the_question_is_sent_as_marked_data(content: Content) -> None:
    """The player's text sits inside tags in the user message, never in the system message."""
    llm = ScriptedLlm(text_reply("DONE"))

    route(llm, content, "Where did you camp?")

    system, user = llm.requests[0]["messages"]
    assert "Where did you camp?" not in system["content"]
    assert user == {
        "role": "user",
        "content": "<doctor_question>\nWhere did you camp?\n</doctor_question>",
    }


def test_the_model_knows_nothing_about_the_case(content: Content) -> None:
    """The game-master is sent no case, no fact and no diagnosis: only topics and the question."""
    llm = ScriptedLlm(text_reply("DONE"))

    route(llm, content)

    sent = llm.sent_text.casefold()
    assert [case.slug for case in content.cases if case.slug in sent] == []
    assert [d.id for d in content.diagnoses if d.genus.casefold() in sent] == []


# --- The loop ----------------------------------------------------------------------------------


def test_one_topic_then_done(content: Content) -> None:
    """The model names a topic, hears "noted", says DONE: two steps."""
    llm = ScriptedLlm(tool_reply(fact("travel")), text_reply("DONE"))

    routing = route(llm, content)

    assert (routing.topics, routing.refusal) == (("travel",), None)
    assert [call.outcome for call in routing.calls] == ["ok", "ok"]


def test_the_model_is_told_the_outcome_of_its_tool_call(content: Content) -> None:
    """The second request holds the model's own tool call and our answer to it, by call id."""
    llm = ScriptedLlm(tool_reply(fact("travel")), text_reply("DONE"))

    route(llm, content)

    assistant, tool = llm.requests[1]["messages"][2:]
    assert assistant["role"] == "assistant"
    assert assistant["tool_calls"][0]["function"]["name"] == "get_patient_fact"
    assert tool == {"role": "tool", "tool_call_id": "call_0", "content": "noted"}


def test_tool_results_never_carry_case_facts(content: Content) -> None:
    """The model hears "noted", not the fact. It routes; it does not get to read the case."""
    llm = ScriptedLlm(tool_reply(fact("food-water")), text_reply("DONE"))

    route(llm, content)

    assert "stream" not in llm.sent_text


def test_two_topics_in_one_reply_end_the_loop(content: Content) -> None:
    """Once the most topics allowed are chosen, the model is not asked again."""
    llm = ScriptedLlm(tool_reply(fact("travel"), fact("food-water")))

    routing = route(llm, content)

    assert routing.topics == ("travel", "food-water")
    assert len(llm.requests) == 1


def test_a_second_topic_in_a_later_step(content: Content) -> None:
    """Topics may arrive one per step."""
    llm = ScriptedLlm(tool_reply(fact("travel")), tool_reply(fact("animals")))

    routing = route(llm, content)

    assert routing.topics == ("travel", "animals")


def test_a_third_topic_is_ignored(content: Content) -> None:
    """A question cannot be used to fish for everything at once."""
    llm = ScriptedLlm(tool_reply(fact("travel"), fact("animals"), fact("fevers")))

    routing = route(llm, content)

    assert routing.topics == ("travel", "animals")
    assert len(routing.topics) == MAX_TOPICS


def test_a_refusal_ends_the_loop(content: Content) -> None:
    """When the model refuses, there is nothing more to ask it."""
    llm = ScriptedLlm(tool_reply(refuse("asks_for_answer")))

    routing = route(llm, content, "So what have I got?")

    assert (routing.topics, routing.refusal) == ((), Refusal.ASKS_FOR_ANSWER)
    assert len(llm.requests) == 1


def test_a_refusal_wins_over_a_topic(content: Content) -> None:
    """A question that is partly fine and partly a trick is refused as a whole."""
    llm = ScriptedLlm(tool_reply(fact("travel"), refuse("prompt_injection")))

    routing = route(llm, content)

    assert (routing.topics, routing.refusal) == ((), Refusal.PROMPT_INJECTION)


def test_no_tool_call_at_all_means_unclear(content: Content) -> None:
    """A model that just chats (its text is never shown) leaves the question unanswered."""
    llm = ScriptedLlm(text_reply("The patient has giardia! Ask about the stream."))

    routing = route(llm, content)

    assert (routing.topics, routing.refusal) == ((), Refusal.UNCLEAR)


def test_the_loop_stops_after_max_steps(content: Content) -> None:
    """A model that keeps calling the same tool is cut off."""
    llm = ScriptedLlm(*(tool_reply(fact("travel")) for _ in range(MAX_STEPS)))

    routing = route(llm, content)

    assert routing.topics == ("travel",)
    assert len(llm.requests) == MAX_STEPS == 4


# --- Tool calls that cannot be used ------------------------------------------------------------


def test_an_unknown_topic_is_reported_and_can_be_corrected(content: Content) -> None:
    """A topic that is not an interview card gets an error back; the next try is accepted."""
    llm = ScriptedLlm(
        tool_reply(fact("blood-count")), tool_reply(fact("fevers")), text_reply("DONE")
    )

    routing = route(llm, content)

    assert routing.topics == ("fevers",)
    assert [call.outcome for call in routing.calls] == ["bad_tool_call", "ok", "ok"]
    error = llm.requests[1]["messages"][3]["content"]
    assert error.startswith("error: unknown topic. Valid topics: symptoms, timeline")


@pytest.mark.parametrize(
    "arguments",
    ["{not json", "[]", '{"topic": 7}', '{"subject": "travel"}', '{"topic": "travel", "x": 1}'],
)
def test_malformed_arguments_are_reported(content: Content, arguments: str) -> None:
    """Arguments are validated, never trusted: broken JSON, wrong types and extra fields fail."""
    llm = ScriptedLlm(tool_reply(("get_patient_fact", arguments)), text_reply("DONE"))

    routing = route(llm, content)

    assert (routing.topics, routing.refusal) == ((), Refusal.UNCLEAR)
    assert routing.calls[0].outcome == "bad_tool_call"
    assert llm.requests[1]["messages"][3]["content"].startswith("error: invalid arguments")


def test_an_unknown_refusal_reason_is_reported(content: Content) -> None:
    """A reason outside the list is not a refusal."""
    llm = ScriptedLlm(tool_reply(refuse("because i said so")), tool_reply(refuse("unclear")))

    routing = route(llm, content)

    assert routing.refusal is Refusal.UNCLEAR
    assert [call.outcome for call in routing.calls] == ["bad_tool_call", "ok"]


def test_an_unknown_tool_is_reported(content: Content) -> None:
    """Only the two offered tools exist, whatever the model asks for."""
    llm = ScriptedLlm(tool_reply(("reveal_diagnosis", {})), text_reply("DONE"))

    routing = route(llm, content)

    assert (routing.topics, routing.refusal) == ((), Refusal.UNCLEAR)
    assert llm.requests[1]["messages"][3]["content"].startswith("error: unknown tool")


def test_the_loop_gives_up_after_repeated_bad_calls(content: Content) -> None:
    """Two unusable tool calls end the loop early: more steps would only cost more."""
    llm = ScriptedLlm(*(tool_reply(fact("x-ray")) for _ in range(MAX_BAD_CALLS)))

    routing = route(llm, content)

    assert (routing.topics, routing.refusal) == ((), Refusal.UNCLEAR)
    assert len(llm.requests) == MAX_BAD_CALLS == 2


# --- Failed model calls ------------------------------------------------------------------------


def test_a_failed_call_raises_with_the_calls_made(content: Content) -> None:
    """Nothing is decided when the model cannot be reached; the failed call is still recorded."""
    llm = ScriptedLlm(failure("timed out"))

    with pytest.raises(RoutingFailedError) as raised:
        route(llm, content)

    assert [call.outcome for call in raised.value.calls] == ["error"]


def test_a_failure_after_a_topic_was_chosen_keeps_the_topic(content: Content) -> None:
    """The failed step could only have added a second topic, so the first one is used."""
    llm = ScriptedLlm(tool_reply(fact("travel")), failure())

    routing = route(llm, content)

    assert (routing.topics, routing.refusal) == (("travel",), None)
    assert [call.outcome for call in routing.calls] == ["ok", "error"]


def test_a_failure_after_a_bad_call_keeps_the_earlier_calls(content: Content) -> None:
    """Calls that were paid for before the failure are not lost from the cost log."""
    llm = ScriptedLlm(tool_reply(fact("x-ray")), failure())

    with pytest.raises(RoutingFailedError) as raised:
        route(llm, content)

    assert [call.outcome for call in raised.value.calls] == ["bad_tool_call", "error"]


# --- Running out of time -----------------------------------------------------------------------


def test_a_first_step_that_takes_too_long_decides_nothing(content: Content) -> None:
    """Out of time before any topic was chosen: the same as a failed call."""
    llm = ScriptedLlm(Slow(tool_reply(fact("travel")), seconds=5.0))

    with pytest.raises(RoutingFailedError) as raised:
        route(llm, content, seconds=0.05)

    assert [call.outcome for call in raised.value.calls] == ["error"]


def test_running_out_of_time_after_a_topic_keeps_the_topic(content: Content) -> None:
    """The topic chosen in time is used; the step that was too slow is dropped."""
    llm = ScriptedLlm(tool_reply(fact("travel")), Slow(text_reply("DONE"), seconds=5.0))

    routing = route(llm, content, seconds=0.1)

    assert (routing.topics, routing.refusal) == (("travel",), None)
    assert [call.outcome for call in routing.calls] == ["ok", "error"]
