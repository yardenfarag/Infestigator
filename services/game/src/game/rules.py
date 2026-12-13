"""The rules of the game: rounds, guesses, winning, losing and the score.

YARDEN IMPLEMENTS THE FOUR FUNCTIONS BELOW. Claude wrote the types, the constants, the docstrings
and the tests in ``services/game/tests/test_rules.py``, and nothing else in this file.

How this module is used
-----------------------
The game service keeps one ``GameState`` per session in Postgres. When the player does something,
the service loads the state, calls one function here, and stores the state it gets back::

    player plays an action card   ->  after_action(state)
    player guesses a diagnosis    ->  after_guess(state, correct=...)
    player picks a treatment      ->  after_treatment(state, correct=...)
    the game has just ended       ->  score(state)

Every function is pure: it reads its arguments and returns a value. No database, no clock, no
randomness, no logging. That is what makes the rules easy to test and impossible for a player to
change from the browser.

``GameState`` is frozen, so a function returns a new state instead of changing the one it was
given. ``dataclasses.replace(state, round=state.round + 1)`` copies a state with some fields
changed.

When the player tries something the rules do not allow, raise ``RuleViolationError`` with a
short message the player can read. The service turns it into a "409 Conflict" response.

The game in one paragraph
-------------------------
A game has at most ``MAX_ROUNDS`` rounds. A round starts when the player plays an action card.
After the result, the player may make one diagnosis guess in that round. A wrong guess means
playing another round before guessing again. A wrong guess in the last round loses the game. A
correct guess moves the game to the treatment step, and picking any treatment wins it.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

MAX_ROUNDS: Final = 10
"""A game has at most this many rounds."""

WIN_BASE_SCORE: Final = 100
"""Score for winning in the first round with no wrong guess, before bonuses."""

ROUND_PENALTY: Final = 10
"""Points lost for each round after the first."""

WRONG_GUESS_PENALTY: Final = 5
"""Points lost for each wrong guess."""

MIN_WIN_SCORE: Final = 5
"""A win never scores less than this before bonuses, so any win beats any loss."""

TREATMENT_BONUS: Final = 10
"""Points added for picking the right treatment."""

MAX_JUDGE_BONUS: Final = 10
"""The most points the judge can add for the player's one-line reason."""

LOSS_SCORE: Final = 0
"""Score of a lost game."""


class GameStatus(StrEnum):
    """Where a game stands."""

    IN_PROGRESS = "in_progress"
    CHOOSING_TREATMENT = "choosing_treatment"
    WON = "won"
    LOST = "lost"


@dataclass(frozen=True, slots=True)
class GameState:
    """Everything the rules need to know about one game.

    Attributes:
        status: Where the game stands.
        round: How many action cards have been played. 0 before the first one.
        wrong_guesses: How many wrong diagnosis guesses were made so far.
        guessed_this_round: Whether the one guess of the current round has been used.
        treatment_correct: Whether the right treatment was picked. ``None`` until one is picked.
    """

    status: GameStatus = GameStatus.IN_PROGRESS
    round: int = 0
    wrong_guesses: int = 0
    guessed_this_round: bool = False
    treatment_correct: bool | None = None


class RuleViolationError(Exception):
    """The player tried a move the rules do not allow right now.

    The message is shown to the player, so write it for them: "Play a card before guessing."
    """


def after_action(state: GameState) -> GameState:
    """Return the state after the player plays an action card.

    Allowed only while the game is in progress and fewer than ``MAX_ROUNDS`` rounds were played.

    The new state has ``round`` one higher and ``guessed_this_round`` set to ``False`` (a new
    round brings a new guess). Everything else stays as it was.

    Raises:
        RuleViolationError: The game is not in progress, or all rounds have been played.
    """
    raise NotImplementedError("Yarden implements this. See the module docstring.")


def after_guess(state: GameState, *, correct: bool) -> GameState:
    """Return the state after the player guesses a diagnosis.

    Allowed only while the game is in progress, after at least one action card was played, and
    when no guess was made yet in the current round.

    In the new state ``guessed_this_round`` is ``True``. Then:

    * A correct guess sets ``status`` to ``CHOOSING_TREATMENT``.
    * A wrong guess raises ``wrong_guesses`` by one. If it was made in round ``MAX_ROUNDS``
      there are no rounds left, so ``status`` becomes ``LOST``. Otherwise the game stays in
      progress.

    Args:
        state: The state before the guess.
        correct: Whether the guessed diagnosis is the right one. The service works this out.

    Raises:
        RuleViolationError: The game is not in progress, no card was played yet, or this
            round's guess was already used.
    """
    raise NotImplementedError("Yarden implements this. See the module docstring.")


def after_treatment(state: GameState, *, correct: bool) -> GameState:
    """Return the state after the player picks a treatment card.

    Allowed only when ``status`` is ``CHOOSING_TREATMENT``. The game is then ``WON`` whichever
    card was picked, and ``treatment_correct`` records whether it was the right one.

    Args:
        state: The state before the pick.
        correct: Whether the picked treatment is the right one. The service works this out.

    Raises:
        RuleViolationError: The game is not at the treatment step.
    """
    raise NotImplementedError("Yarden implements this. See the module docstring.")


def score(state: GameState, *, judge_bonus: int = 0) -> int:
    """Return the final score of a finished game.

    A lost game scores ``LOSS_SCORE``, and the judge bonus is ignored.

    A won game scores::

        base  = WIN_BASE_SCORE
                - ROUND_PENALTY * (rounds after the first)
                - WRONG_GUESS_PENALTY * wrong_guesses
        base  = at least MIN_WIN_SCORE
        total = base + TREATMENT_BONUS (only if the treatment was right) + judge_bonus

    The minimum applies to the base only, so bonuses always count.

    Args:
        state: The state of a game that is ``WON`` or ``LOST``.
        judge_bonus: Points from the judge, from 0 to ``MAX_JUDGE_BONUS``. The judge arrives in
            step 5; until then the service passes nothing and the default of 0 applies.

    Raises:
        ValueError: The game is not finished, or ``judge_bonus`` is outside its range. These are
            mistakes in our own code, not moves by the player, so they are not
            ``RuleViolationError``.
    """
    raise NotImplementedError("Yarden implements this. See the module docstring.")
