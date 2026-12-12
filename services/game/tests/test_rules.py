"""Tests for the game rules in ``game/rules.py``, which Yarden implements.

Until a function is implemented it raises ``NotImplementedError`` and its tests are reported as
"xfailed" (expected to fail), so the test run stays green. As each function is written its tests
start running for real: a correct implementation passes, a wrong one fails. Nothing here needs
editing while implementing.

Reading the tables: each row is one situation. ``S(...)`` builds a state from the default one
(in progress, round 0, no wrong guesses, no guess used) with the given fields changed.
"""

from typing import Any

import pytest
from game import rules
from game.rules import MAX_ROUNDS, GameState, GameStatus, RuleViolationError

pytestmark = pytest.mark.needs_rules

IN_PROGRESS = GameStatus.IN_PROGRESS
CHOOSING = GameStatus.CHOOSING_TREATMENT
WON = GameStatus.WON
LOST = GameStatus.LOST


def S(**changes: Any) -> GameState:
    """Build a state: the default one with some fields changed."""
    return GameState(**changes)


# --- after_action ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # The first card of the game starts round 1.
        (S(), S(round=1)),
        # A card played without guessing: the round simply goes up.
        (S(round=1), S(round=2)),
        # A new round brings a new guess, and keeps the count of wrong guesses.
        (
            S(round=3, wrong_guesses=2, guessed_this_round=True),
            S(round=4, wrong_guesses=2, guessed_this_round=False),
        ),
        # The last card that may be played.
        (S(round=MAX_ROUNDS - 1), S(round=MAX_ROUNDS)),
    ],
)
def test_action_starts_the_next_round(before: GameState, after: GameState) -> None:
    """Playing a card raises the round by one and frees up the round's guess."""
    assert rules.after_action(before) == after


@pytest.mark.parametrize(
    "state",
    [
        S(round=MAX_ROUNDS),  # all rounds played: only a guess is left
        S(status=CHOOSING, round=2, guessed_this_round=True),  # diagnosed: pick a treatment
        S(status=WON, round=2, guessed_this_round=True, treatment_correct=True),
        S(status=LOST, round=MAX_ROUNDS, wrong_guesses=1, guessed_this_round=True),
    ],
)
def test_action_is_refused_when_no_card_may_be_played(state: GameState) -> None:
    """No card after the last round, and none once the diagnosis is made or the game is over."""
    with pytest.raises(RuleViolationError):
        rules.after_action(state)


def test_action_does_not_change_the_state_it_was_given() -> None:
    """The functions return a new state. The old one stays as it was."""
    before = S(round=1)

    rules.after_action(before)

    assert before == S(round=1)


# --- after_guess -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "correct", "after"),
    [
        # Right on the first try.
        (S(round=1), True, S(status=CHOOSING, round=1, guessed_this_round=True)),
        # Right after earlier mistakes: the mistakes stay on the record.
        (
            S(round=4, wrong_guesses=2),
            True,
            S(status=CHOOSING, round=4, wrong_guesses=2, guessed_this_round=True),
        ),
        # Right in the very last round still wins.
        (
            S(round=MAX_ROUNDS, wrong_guesses=3),
            True,
            S(status=CHOOSING, round=MAX_ROUNDS, wrong_guesses=3, guessed_this_round=True),
        ),
        # Wrong with rounds left: one more wrong guess, and the game goes on.
        (S(round=1), False, S(round=1, wrong_guesses=1, guessed_this_round=True)),
        (
            S(round=MAX_ROUNDS - 1, wrong_guesses=4),
            False,
            S(round=MAX_ROUNDS - 1, wrong_guesses=5, guessed_this_round=True),
        ),
        # Wrong in the last round: the patient dies.
        (
            S(round=MAX_ROUNDS),
            False,
            S(status=LOST, round=MAX_ROUNDS, wrong_guesses=1, guessed_this_round=True),
        ),
    ],
)
def test_guess_moves_the_game_on(before: GameState, correct: bool, after: GameState) -> None:
    """A right guess leads to the treatment step. A wrong one costs a point or the game."""
    assert rules.after_guess(before, correct=correct) == after


@pytest.mark.parametrize(
    "state",
    [
        S(),  # no card played yet: nothing to base a guess on
        S(round=2, wrong_guesses=1, guessed_this_round=True),  # this round's guess is used
        S(status=CHOOSING, round=2, guessed_this_round=True),
        S(status=WON, round=2, guessed_this_round=True, treatment_correct=False),
        S(status=LOST, round=MAX_ROUNDS, wrong_guesses=1, guessed_this_round=True),
    ],
)
@pytest.mark.parametrize("correct", [True, False])
def test_guess_is_refused_when_no_guess_may_be_made(state: GameState, correct: bool) -> None:
    """One guess per round, only after a card, and only while the game is in progress."""
    with pytest.raises(RuleViolationError):
        rules.after_guess(state, correct=correct)


# --- after_treatment ---------------------------------------------------------------------------


@pytest.mark.parametrize("correct", [True, False])
def test_any_treatment_pick_wins_the_game(correct: bool) -> None:
    """The game is won whichever card is picked. The state records whether it was right."""
    before = S(status=CHOOSING, round=3, wrong_guesses=1, guessed_this_round=True)

    after = rules.after_treatment(before, correct=correct)

    assert after == S(
        status=WON, round=3, wrong_guesses=1, guessed_this_round=True, treatment_correct=correct
    )


@pytest.mark.parametrize(
    "state",
    [
        S(round=3),
        S(status=WON, round=3, guessed_this_round=True, treatment_correct=True),
        S(status=LOST, round=MAX_ROUNDS, wrong_guesses=1, guessed_this_round=True),
    ],
)
def test_treatment_is_refused_outside_the_treatment_step(state: GameState) -> None:
    """A treatment can only be picked right after a correct diagnosis, and only once."""
    with pytest.raises(RuleViolationError):
        rules.after_treatment(state, correct=True)


# --- score -------------------------------------------------------------------------------------


def won(round_: int, wrong_guesses: int, *, treatment: bool) -> GameState:
    """Build the state of a game won in a given round."""
    return S(
        status=WON,
        round=round_,
        wrong_guesses=wrong_guesses,
        guessed_this_round=True,
        treatment_correct=treatment,
    )


@pytest.mark.parametrize(
    ("state", "judge_bonus", "expected"),
    [
        # The perfect game: round 1, no mistakes, right treatment, full judge bonus.
        (won(1, 0, treatment=True), 10, 120),
        # Round 1 with nothing extra is the base score.
        (won(1, 0, treatment=False), 0, 100),
        # Each round after the first costs 10.
        (won(2, 0, treatment=False), 0, 90),
        (won(5, 0, treatment=False), 0, 60),
        (won(10, 0, treatment=False), 0, 10),
        # Each wrong guess costs 5.
        (won(2, 1, treatment=False), 0, 85),
        (won(4, 3, treatment=False), 0, 55),
        # The base never drops below 5 ...
        (won(10, 1, treatment=False), 0, 5),
        (won(10, 9, treatment=False), 0, 5),
        (won(8, 9, treatment=False), 0, 5),
        # ... and bonuses are added on top of that floor.
        (won(10, 9, treatment=True), 0, 15),
        (won(10, 9, treatment=True), 7, 22),
        # The bonuses on an ordinary win.
        (won(3, 1, treatment=True), 0, 85),
        (won(3, 1, treatment=False), 4, 79),
        (won(3, 1, treatment=True), 10, 95),
    ],
)
def test_score_of_a_won_game(state: GameState, judge_bonus: int, expected: int) -> None:
    """100, minus 10 per extra round, minus 5 per wrong guess, at least 5, plus bonuses."""
    assert rules.score(state, judge_bonus=judge_bonus) == expected


def test_judge_bonus_defaults_to_zero() -> None:
    """Until the judge exists the service passes no bonus."""
    assert rules.score(won(2, 0, treatment=True)) == 100


@pytest.mark.parametrize("judge_bonus", [0, 10])
def test_a_lost_game_scores_zero(judge_bonus: int) -> None:
    """A loss is worth nothing, whatever the judge thought of the reasoning."""
    lost = S(status=LOST, round=MAX_ROUNDS, wrong_guesses=4, guessed_this_round=True)

    assert rules.score(lost, judge_bonus=judge_bonus) == 0


def test_any_win_beats_any_loss() -> None:
    """The worst possible win still scores more than a loss."""
    worst_win = won(MAX_ROUNDS, MAX_ROUNDS - 1, treatment=False)
    lost = S(status=LOST, round=MAX_ROUNDS, wrong_guesses=MAX_ROUNDS, guessed_this_round=True)

    assert rules.score(worst_win) > rules.score(lost)


@pytest.mark.parametrize(
    "state", [S(), S(round=3), S(status=CHOOSING, round=3, guessed_this_round=True)]
)
def test_an_unfinished_game_has_no_score(state: GameState) -> None:
    """Asking for the score of a game that is still going is a bug in the caller."""
    with pytest.raises(ValueError, match=r".+"):
        rules.score(state)


@pytest.mark.parametrize("judge_bonus", [-1, 11])
def test_judge_bonus_outside_its_range_is_refused(judge_bonus: int) -> None:
    """The judge may add 0 to 10 points. Anything else is a bug in the caller."""
    with pytest.raises(ValueError, match=r".+"):
        rules.score(won(1, 0, treatment=True), judge_bonus=judge_bonus)
