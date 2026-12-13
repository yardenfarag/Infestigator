"""The game service's HTTP API against a real Postgres started in Docker.

Every test plays the Giardia case (``stream-water-camper``) unless it says otherwise, so the
expected texts and the right answers are known.
"""

import asyncio
from collections.abc import Iterator, Sequence
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient
from game.agents.guardrails import MAX_QUESTION_LENGTH, REFUSAL_LINES, Refusal
from game.app import create_app
from game.content import Case
from game.llm.scripted import COMPLETION_TOKENS, PROMPT_TOKENS, ScriptedLlm, text_reply, tool_reply
from game.rules import MAX_ROUNDS
from game.settings import GameSettings

pytestmark = pytest.mark.integration

CASE = "stream-water-camper"
RIGHT_DIAGNOSIS = "giardia-duodenalis"
WRONG_DIAGNOSIS = "ascaris-lumbricoides"
RIGHT_TREATMENT = "metronidazole"
WRONG_TREATMENT = "praziquantel"
TEN_ACTIONS = [
    "symptoms",
    "timeline",
    "travel",
    "food-water",
    "animals",
    "household",
    "nights",
    "fevers",
    "bathroom",
    "daily-life",
]


def deal_giardia(cases: Sequence[Case]) -> Case:
    """Always choose the Giardia case, where the real service would choose at random."""
    return next(case for case in cases if case.slug == CASE)


@pytest.fixture
def api(postgres_url: str, make_settings: Any) -> Iterator[TestClient]:
    """The whole app against the real Postgres, always dealing the Giardia case."""
    settings: GameSettings = make_settings(postgres_url)
    with TestClient(create_app(settings, pick_case=deal_giardia)) as client:
        yield client


class Game:
    """A started game and the calls a player can make in it. Keeps the tests short."""

    def __init__(self, api: TestClient) -> None:
        """Start a game and remember its id and token."""
        self._api = api
        self.started = api.post("/sessions")
        body = self.started.json()
        self.id: str = body["session"]["session_id"]
        self.token: str = body["token"]

    @property
    def headers(self) -> dict[str, str]:
        """The header that proves these requests come from the player."""
        return {"Authorization": f"Bearer {self.token}"}

    def state(self) -> Any:
        """Fetch the game as the player sees it."""
        return self._api.get(f"/sessions/{self.id}", headers=self.headers)

    def play(self, action_id: str, *, key: str | None = None) -> Any:
        """Play an action card, optionally with an idempotency key."""
        headers = self.headers | ({"Idempotency-Key": key} if key else {})
        return self._api.post(
            f"/sessions/{self.id}/actions", json={"action_id": action_id}, headers=headers
        )

    def ask(self, question: str, *, key: str | None = None) -> Any:
        """Type a question to the patient, optionally with an idempotency key."""
        headers = self.headers | ({"Idempotency-Key": key} if key else {})
        return self._api.post(
            f"/sessions/{self.id}/questions", json={"question": question}, headers=headers
        )

    def guess(self, diagnosis_id: str) -> Any:
        """Guess the diagnosis."""
        return self._api.post(
            f"/sessions/{self.id}/diagnosis",
            json={"diagnosis_id": diagnosis_id},
            headers=self.headers,
        )

    def treat(self, treatment_id: str) -> Any:
        """Pick a treatment card."""
        return self._api.post(
            f"/sessions/{self.id}/treatment",
            json={"treatment_id": treatment_id},
            headers=self.headers,
        )


def error_code(response: Any) -> str:
    """Return the machine-readable code of an error response."""
    code: str = response.json()["error"]["code"]
    return code


# --- Routes that do not go through the rules ---------------------------------------------------


def test_healthz_says_ok(api: TestClient) -> None:
    """Liveness answers without touching the database."""
    assert api.get("/healthz").json() == {"status": "ok"}


def test_readyz_is_ready_when_postgres_answers(api: TestClient) -> None:
    """Readiness succeeds and names the dependency it checked."""
    response = api.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok"}}


def test_diagnosis_search_returns_matches(api: TestClient) -> None:
    """Three letters list the matching diagnoses, without saying which are playable."""
    response = api.get("/diagnoses", params={"q": "gia"})

    assert response.status_code == 200
    assert response.json()[0] == {
        "id": "giardia-duodenalis",
        "name": "Giardia duodenalis",
        "disease": "Giardiasis",
    }


def test_diagnosis_search_refuses_two_letters(api: TestClient) -> None:
    """The server enforces the three-letter rule, whatever the browser does."""
    response = api.get("/diagnoses", params={"q": "gi"})

    assert response.status_code == 422
    assert error_code(response) == "query_too_short"


def test_diagnosis_search_needs_a_query(api: TestClient) -> None:
    """There is no way to list the whole catalog."""
    response = api.get("/diagnoses")

    assert response.status_code == 422
    assert error_code(response) == "validation_error"


def test_unknown_session_is_not_found(api: TestClient) -> None:
    """A made-up session id gets 404 in the standard error shape."""
    response = api.get(f"/sessions/{uuid4()}", headers={"Authorization": "Bearer anything"})

    assert response.status_code == 404
    assert error_code(response) == "not_found"


def test_request_without_token_is_unauthorized(api: TestClient) -> None:
    """A session route without a bearer token gets 401."""
    response = api.get(f"/sessions/{uuid4()}")

    assert response.status_code == 401
    assert error_code(response) == "unauthorized"


def test_malformed_session_id_is_a_validation_error(api: TestClient) -> None:
    """A session id that is not a UUID is refused before any database call."""
    response = api.get("/sessions/not-a-uuid", headers={"Authorization": "Bearer anything"})

    assert response.status_code == 422


# --- Starting and reading a game ---------------------------------------------------------------


@pytest.mark.needs_rules
def test_start_returns_a_fresh_game_and_its_token(api: TestClient) -> None:
    """A new game is in progress at round 0, with every card and nothing revealed."""
    game = Game(api)
    session = game.started.json()["session"]

    assert game.started.status_code == 201
    assert len(game.token) >= 40
    assert session["status"] == "in_progress"
    assert (session["round"], session["max_rounds"], session["wrong_guesses"]) == (0, 10, 0)
    assert (session["can_play_action"], session["can_guess"]) == (True, False)
    assert session["patient"] == {"name": "Robin Brook", "age": 29, "sex": "F"}
    assert len(session["intake"]) == 3
    assert len(session["cards"]) == 24
    assert session["actions"] == []
    assert session["questions"] == []
    assert session["guesses"] == []
    assert session["treatment_cards"] is None
    assert session["outcome"] is None


@pytest.mark.needs_rules
def test_a_new_game_does_not_reveal_its_case(api: TestClient) -> None:
    """Neither the case slug nor the diagnosis id appears anywhere in a new game's answer."""
    text = Game(api).started.text

    assert CASE not in text
    assert RIGHT_DIAGNOSIS not in text


@pytest.mark.needs_rules
def test_state_can_be_fetched_with_the_token(api: TestClient) -> None:
    """Fetching the game returns the same view that starting it did."""
    game = Game(api)

    assert game.state().json() == game.started.json()["session"]


@pytest.mark.needs_rules
def test_wrong_token_is_unauthorized(api: TestClient) -> None:
    """Another game's token does not open this game."""
    game, other = Game(api), Game(api)

    response = api.get(f"/sessions/{game.id}", headers=other.headers)

    assert response.status_code == 401
    assert error_code(response) == "unauthorized"


# --- Playing action cards ----------------------------------------------------------------------


@pytest.mark.needs_rules
def test_playing_a_card_reveals_the_case_result(api: TestClient) -> None:
    """A card the case describes returns the case's text and starts round 1."""
    game = Game(api)

    session = game.play("food-water").json()

    assert session["round"] == 1
    assert (session["can_play_action"], session["can_guess"]) == (True, True)
    assert session["actions"] == [
        {
            "round": 1,
            "action_id": "food-water",
            "kind": "interview",
            "label": "Eaten or drunk anything adventurous?",
            "text": (
                "On the camping trip the water filter broke, so drank straight from a clear "
                "mountain stream for two days."
            ),
            "illustration": None,
        }
    ]


@pytest.mark.needs_rules
def test_a_card_the_case_says_nothing_about_gives_the_default_result(api: TestClient) -> None:
    """An unhelpful card still answers, with the action's default result."""
    game = Game(api)

    session = game.play("tape-test").json()

    assert session["actions"][0]["text"] == "Nothing but tape. No eggs seen."


@pytest.mark.needs_rules
def test_a_microscopy_result_carries_its_illustration(api: TestClient) -> None:
    """A lab result can name a drawing, by its shape and not by the organism."""
    game = Game(api)

    action = game.play("stool-microscopy").json()["actions"][0]

    assert action["kind"] == "lab"
    assert action["illustration"] == "pear-shaped-flagellate"
    assert "giardia" not in action["text"].casefold()


@pytest.mark.needs_rules
def test_played_cards_are_stored(api: TestClient) -> None:
    """What was played is still there when the game is fetched again."""
    game = Game(api)
    game.play("travel")
    game.play("fevers")

    session = game.state().json()

    assert [(a["round"], a["action_id"]) for a in session["actions"]] == [
        (1, "travel"),
        (2, "fevers"),
    ]


@pytest.mark.needs_rules
def test_unknown_action_is_refused(api: TestClient) -> None:
    """A card that does not exist costs nothing and says so."""
    game = Game(api)

    response = game.play("x-ray")

    assert response.status_code == 422
    assert error_code(response) == "unknown_choice"
    assert game.state().json()["round"] == 0


@pytest.mark.needs_rules
def test_no_card_after_the_last_round(api: TestClient) -> None:
    """After ten cards the eleventh is refused."""
    game = Game(api)
    for action_id in TEN_ACTIONS:
        assert game.play(action_id).status_code == 200

    response = game.play("medical-history")

    assert response.status_code == 409
    assert error_code(response) == "rule_violation"
    assert game.state().json()["round"] == MAX_ROUNDS


# --- Idempotency and concurrency ---------------------------------------------------------------


@pytest.mark.needs_rules
def test_retrying_with_the_same_key_plays_the_card_once(api: TestClient) -> None:
    """A retried request returns the same game and does not use up a second round."""
    game = Game(api)

    first = game.play("travel", key="retry-key-0001")
    second = game.play("travel", key="retry-key-0001")

    assert second.status_code == 200
    assert second.json() == first.json()
    assert second.json()["round"] == 1


@pytest.mark.needs_rules
def test_reusing_a_key_for_a_different_card_is_refused(api: TestClient) -> None:
    """A key belongs to one move. Using it for another is a client bug, and is reported."""
    game = Game(api)
    game.play("travel", key="retry-key-0002")

    response = game.play("fevers", key="retry-key-0002")

    assert response.status_code == 409
    assert error_code(response) == "idempotency_conflict"


@pytest.mark.needs_rules
def test_a_malformed_idempotency_key_is_refused(api: TestClient) -> None:
    """Keys are 8 to 64 safe characters."""
    game = Game(api)

    response = game.play("travel", key="short")

    assert response.status_code == 422
    assert error_code(response) == "validation_error"


@pytest.mark.needs_rules
def test_cards_played_at_the_same_moment_each_get_their_own_round(
    postgres_url: str, make_settings: Any
) -> None:
    """Five requests sent together are applied one after the other, in rounds 1 to 5.

    Without the row lock in ``SessionStore.update`` they would all read "round 0", all try to
    store round 1, and all but one would fail.
    """
    app = create_app(make_settings(postgres_url), pick_case=deal_giardia)
    cards = TEN_ACTIONS[:5]

    async def play_all_at_once() -> list[httpx2.Response]:
        """Start a game, then send five cards concurrently."""
        transport = httpx2.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(transport=transport, base_url="http://game", timeout=30) as client,
        ):
            started = (await client.post("/sessions")).json()
            url = f"/sessions/{started['session']['session_id']}/actions"
            headers = {"Authorization": f"Bearer {started['token']}"}
            return await asyncio.gather(
                *(client.post(url, json={"action_id": card}, headers=headers) for card in cards)
            )

    responses = asyncio.run(play_all_at_once())

    assert [response.status_code for response in responses] == [200] * 5
    assert sorted(response.json()["round"] for response in responses) == [1, 2, 3, 4, 5]


# --- Guessing ----------------------------------------------------------------------------------


@pytest.mark.needs_rules
def test_guessing_before_any_card_is_refused(api: TestClient) -> None:
    """There is nothing to base a guess on before the first card."""
    game = Game(api)

    response = game.guess(RIGHT_DIAGNOSIS)

    assert response.status_code == 409
    assert error_code(response) == "rule_violation"


@pytest.mark.needs_rules
def test_a_wrong_guess_is_recorded_and_uses_up_the_rounds_guess(api: TestClient) -> None:
    """A wrong guess counts, is listed, and blocks another guess until the next card."""
    game = Game(api)
    game.play("travel")

    session = game.guess(WRONG_DIAGNOSIS).json()

    assert session["status"] == "in_progress"
    assert session["wrong_guesses"] == 1
    assert (session["can_play_action"], session["can_guess"]) == (True, False)
    assert session["guesses"] == [
        {
            "round": 1,
            "diagnosis_id": WRONG_DIAGNOSIS,
            "name": "Ascaris lumbricoides",
            "correct": False,
        }
    ]
    assert session["outcome"] is None


@pytest.mark.needs_rules
def test_only_one_guess_per_round(api: TestClient) -> None:
    """A second guess in the same round is refused, even if it would be right."""
    game = Game(api)
    game.play("travel")
    game.guess(WRONG_DIAGNOSIS)

    response = game.guess(RIGHT_DIAGNOSIS)

    assert response.status_code == 409
    assert error_code(response) == "rule_violation"


@pytest.mark.needs_rules
def test_a_new_card_allows_a_new_guess(api: TestClient) -> None:
    """After a wrong guess, playing another card frees up the next guess."""
    game = Game(api)
    game.play("travel")
    game.guess(WRONG_DIAGNOSIS)
    game.play("fevers")

    session = game.guess(RIGHT_DIAGNOSIS).json()

    assert session["status"] == "choosing_treatment"
    assert session["wrong_guesses"] == 1


@pytest.mark.needs_rules
def test_guessing_a_diagnosis_that_does_not_exist_is_refused(api: TestClient) -> None:
    """Only entries of the selector can be guessed."""
    game = Game(api)
    game.play("travel")

    response = game.guess("made-up-parasite")

    assert response.status_code == 422
    assert error_code(response) == "unknown_choice"


# --- Winning and losing ------------------------------------------------------------------------


@pytest.mark.needs_rules
def test_a_correct_guess_offers_four_treatments_and_reveals_nothing_else(
    api: TestClient,
) -> None:
    """The treatment step shows the four cards of the case, and no outcome yet."""
    game = Game(api)
    game.play("stool-microscopy")

    session = game.guess(RIGHT_DIAGNOSIS).json()

    assert session["status"] == "choosing_treatment"
    assert (session["can_play_action"], session["can_guess"]) == (False, False)
    assert [card["id"] for card in session["treatment_cards"]] == [
        "metronidazole",
        "praziquantel",
        "amoxicillin",
        "loperamide",
    ]
    assert session["outcome"] is None


@pytest.mark.needs_rules
def test_winning_in_round_one_with_the_right_treatment_scores_110(api: TestClient) -> None:
    """The best game without the judge: 100 for round one plus 10 for the treatment."""
    game = Game(api)
    game.play("stool-microscopy")
    game.guess(RIGHT_DIAGNOSIS)

    session = game.treat(RIGHT_TREATMENT).json()

    assert session["status"] == "won"
    assert session["treatment_cards"] is None
    outcome = session["outcome"]
    assert outcome["score"] == 110
    assert outcome["diagnosis_name"] == "Giardia duodenalis"
    assert outcome["disease"] == "Giardiasis"
    assert (outcome["chosen_treatment_id"], outcome["treatment_correct"]) == (
        RIGHT_TREATMENT,
        True,
    )
    assert outcome["lesson"]["headline"] == "Giardia duodenalis: the parasite with a face"


@pytest.mark.needs_rules
def test_a_wrong_treatment_still_wins_and_shows_the_right_one(api: TestClient) -> None:
    """Round 3 with one wrong guess and the wrong treatment: 100 - 20 - 5 = 75."""
    game = Game(api)
    game.play("travel")
    game.guess(WRONG_DIAGNOSIS)
    game.play("fevers")
    game.play("stool-microscopy")
    game.guess(RIGHT_DIAGNOSIS)

    session = game.treat(WRONG_TREATMENT).json()

    assert session["status"] == "won"
    outcome = session["outcome"]
    assert outcome["score"] == 75
    assert (outcome["chosen_treatment_id"], outcome["treatment_correct"]) == (
        WRONG_TREATMENT,
        False,
    )
    assert outcome["right_treatment"]["id"] == RIGHT_TREATMENT


@pytest.mark.needs_rules
def test_a_treatment_the_case_does_not_offer_is_refused(api: TestClient) -> None:
    """Only the four offered cards can be picked. The game stays at the treatment step."""
    game = Game(api)
    game.play("stool-microscopy")
    game.guess(RIGHT_DIAGNOSIS)

    response = game.treat("albendazole")

    assert response.status_code == 422
    assert error_code(response) == "unknown_choice"
    assert game.state().json()["status"] == "choosing_treatment"


@pytest.mark.needs_rules
def test_treatment_before_a_correct_diagnosis_is_refused(api: TestClient) -> None:
    """The treatment step cannot be skipped to."""
    game = Game(api)
    game.play("travel")

    response = game.treat(RIGHT_TREATMENT)

    assert response.status_code == 409
    assert error_code(response) == "rule_violation"


@pytest.mark.needs_rules
def test_ten_wrong_rounds_lose_the_game_and_reveal_the_answer(api: TestClient) -> None:
    """A wrong guess in round ten ends the game with score 0 and the lesson."""
    game = Game(api)
    for action_id in TEN_ACTIONS:
        game.play(action_id)
        last = game.guess(WRONG_DIAGNOSIS)

    session = last.json()

    assert session["status"] == "lost"
    assert session["wrong_guesses"] == MAX_ROUNDS
    assert (session["can_play_action"], session["can_guess"]) == (False, False)
    outcome = session["outcome"]
    assert outcome["score"] == 0
    assert outcome["diagnosis_name"] == "Giardia duodenalis"
    assert (outcome["chosen_treatment_id"], outcome["treatment_correct"]) == (None, None)
    assert outcome["right_treatment"]["id"] == RIGHT_TREATMENT


@pytest.mark.needs_rules
def test_nothing_can_be_played_after_the_game_is_over(api: TestClient) -> None:
    """A finished game refuses cards, guesses and treatments."""
    game = Game(api)
    game.play("stool-microscopy")
    game.guess(RIGHT_DIAGNOSIS)
    game.treat(RIGHT_TREATMENT)

    assert game.play("travel").status_code == 409
    assert game.guess(RIGHT_DIAGNOSIS).status_code == 409
    assert game.treat(RIGHT_TREATMENT).status_code == 409


# --- The patient's voice and typed questions ---------------------------------------------------
#
# These tests give the app a scripted model. The ``api`` fixture above has none, which is how the
# service runs without an API key: every earlier test therefore sees the plain case texts.

STREAM_FACT = (
    "On the camping trip the water filter broke, so drank straight from a clear mountain "
    "stream for two days."
)
SPOKEN = "I drank from a stream when my filter broke. Not my finest hour, doc!"
ROUTE_TO_FOOD_WATER = (
    tool_reply(("get_patient_fact", {"topic": "food-water"})),
    text_reply("DONE"),
)
QUESTION = "Where did your drinking water come from?"


def game_with_model(
    postgres_url: str, make_settings: Any, llm: ScriptedLlm, **settings: Any
) -> TestClient:
    """Build the app with a scripted model in place of OpenRouter."""
    return TestClient(
        create_app(make_settings(postgres_url, **settings), pick_case=deal_giardia, llm=llm)
    )


def test_a_question_must_have_text_and_fit_the_box(api: TestClient) -> None:
    """An empty question, or one longer than the box allows, is refused before anything else."""
    url = f"/sessions/{uuid4()}/questions"
    headers = {"Authorization": "Bearer anything"}

    for question in ["", "   ", "x" * (MAX_QUESTION_LENGTH + 1)]:
        response = api.post(url, json={"question": question}, headers=headers)
        assert response.status_code == 422
        assert error_code(response) == "validation_error"


@pytest.mark.needs_rules
def test_an_interview_card_is_answered_in_the_patients_voice(
    postgres_url: str, make_settings: Any
) -> None:
    """With a model, an interview card shows the model's line instead of the case text."""
    llm = ScriptedLlm(text_reply(SPOKEN))
    with game_with_model(postgres_url, make_settings, llm) as api:
        session = Game(api).play("food-water").json()

    assert session["actions"][0]["text"] == SPOKEN
    assert session["round"] == 1


@pytest.mark.needs_rules
def test_exam_and_lab_cards_never_call_a_model(postgres_url: str, make_settings: Any) -> None:
    """Findings and lab results are shown exactly as written: a model may not reword them."""
    llm = ScriptedLlm()  # no replies: any model call would fail the test
    with game_with_model(postgres_url, make_settings, llm) as api:
        game = Game(api)
        exam = game.play("abdomen").json()["actions"][0]
        lab = game.play("stool-microscopy").json()["actions"][1]

    assert exam["text"].startswith("Bloated and mildly tender")
    assert lab["illustration"] == "pear-shaped-flagellate"
    assert llm.requests == []


@pytest.mark.needs_rules
def test_a_card_answer_that_names_the_parasite_is_replaced_by_the_case_text(
    postgres_url: str, make_settings: Any
) -> None:
    """Two spoiled replies in a row: the player sees the plain fact, never the leak."""
    llm = ScriptedLlm(text_reply("Giardia, I bet!"), text_reply("Beaver fever?"))
    with game_with_model(postgres_url, make_settings, llm) as api:
        game = Game(api)
        played = game.play("food-water")

    assert played.json()["actions"][0]["text"] == STREAM_FACT
    # The whole answer is searched, not only the card's text, for the words of the two replies.
    assert "i bet" not in played.text.casefold()
    assert "beaver fever" not in played.text.casefold()


@pytest.mark.needs_rules
def test_a_typed_question_is_answered_and_uses_the_round(
    postgres_url: str, make_settings: Any
) -> None:
    """A question takes the place of a card: round 1 starts and a guess becomes possible."""
    llm = ScriptedLlm(*ROUTE_TO_FOOD_WATER, text_reply(SPOKEN))
    with game_with_model(postgres_url, make_settings, llm) as api:
        game = Game(api)
        asked = game.ask(f"  {QUESTION}  ")
        fetched = game.state().json()

    session = asked.json()
    assert asked.status_code == 200
    assert session["round"] == 1
    assert (session["can_play_action"], session["can_guess"]) == (True, True)
    assert session["questions"] == [
        {"round": 1, "question": QUESTION, "text": SPOKEN, "refused": False}
    ]
    assert session["actions"] == []
    assert fetched == session


@pytest.mark.needs_rules
def test_a_refused_question_still_uses_the_round(postgres_url: str, make_settings: Any) -> None:
    """Asking for the answer gets a fixed line, costs the round and reaches no model."""
    llm = ScriptedLlm()
    with game_with_model(postgres_url, make_settings, llm) as api:
        session = Game(api).ask("What is the diagnosis?").json()

    assert session["round"] == 1
    assert session["questions"] == [
        {
            "round": 1,
            "question": "What is the diagnosis?",
            "text": REFUSAL_LINES[Refusal.ASKS_FOR_ANSWER],
            "refused": True,
        }
    ]
    assert llm.requests == []


@pytest.mark.needs_rules
def test_cards_and_questions_share_the_rounds(postgres_url: str, make_settings: Any) -> None:
    """A card, then a question, then a card: rounds 1, 2 and 3."""
    llm = ScriptedLlm(*ROUTE_TO_FOOD_WATER, text_reply(SPOKEN))
    with game_with_model(postgres_url, make_settings, llm) as api:
        game = Game(api)
        game.play("stool-microscopy")
        game.ask(QUESTION)
        session = game.play("blood-count").json()

    assert [action["round"] for action in session["actions"]] == [1, 3]
    assert [question["round"] for question in session["questions"]] == [2]


@pytest.mark.needs_rules
def test_without_a_model_a_question_is_unavailable_and_free(api: TestClient) -> None:
    """No API key: the question box answers 503 and the round is not used."""
    game = Game(api)

    response = game.ask(QUESTION)

    assert response.status_code == 503
    assert error_code(response) == "llm_unavailable"
    assert game.state().json()["round"] == 0


@pytest.mark.needs_rules
def test_past_the_token_budget_questions_stop_and_cards_go_on(
    postgres_url: str, make_settings: Any
) -> None:
    """One card uses up a tiny budget: the next question gets 429, the next card plain facts."""
    llm = ScriptedLlm(text_reply(SPOKEN))
    budget = PROMPT_TOKENS + COMPLETION_TOKENS
    with game_with_model(postgres_url, make_settings, llm, token_budget=budget) as api:
        game = Game(api)
        game.play("food-water")
        asked = game.ask(QUESTION)
        played = game.play("fevers")

    assert asked.status_code == 429
    assert error_code(asked) == "budget_exhausted"
    assert played.status_code == 200
    assert played.json()["round"] == 2
    assert played.json()["actions"][1]["text"] == "No fever and no chills."


@pytest.mark.needs_rules
def test_retrying_a_question_with_the_same_key_asks_the_model_once(
    postgres_url: str, make_settings: Any
) -> None:
    """A retried question returns the stored answer: no second round and no second model call."""
    llm = ScriptedLlm(*ROUTE_TO_FOOD_WATER, text_reply(SPOKEN))
    with game_with_model(postgres_url, make_settings, llm) as api:
        game = Game(api)
        first = game.ask(QUESTION, key="question-key-01")
        second = game.ask(QUESTION, key="question-key-01")

    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(llm.requests) == 3


@pytest.mark.needs_rules
def test_reusing_a_key_for_a_different_question_is_refused(
    postgres_url: str, make_settings: Any
) -> None:
    """A key belongs to one question."""
    llm = ScriptedLlm(*ROUTE_TO_FOOD_WATER, text_reply(SPOKEN))
    with game_with_model(postgres_url, make_settings, llm) as api:
        game = Game(api)
        game.ask(QUESTION, key="question-key-02")
        response = game.ask("How are you sleeping?", key="question-key-02")

    assert response.status_code == 409
    assert error_code(response) == "idempotency_conflict"


@pytest.mark.needs_rules
def test_no_question_after_the_last_round(postgres_url: str, make_settings: Any) -> None:
    """After ten rounds a question is refused by the rules, before any model is called."""
    llm = ScriptedLlm()
    with game_with_model(postgres_url, make_settings, llm) as api:
        game = Game(api)
        for card in ["temperature", "abdomen", "skin", "eyes", "lymph-nodes", "chest"]:
            game.play(card)
        for card in ["blood-count", "blood-smear", "stool-microscopy", "tape-test"]:
            game.play(card)
        response = game.ask(QUESTION)

    assert response.status_code == 409
    assert error_code(response) == "rule_violation"
    assert llm.requests == []
