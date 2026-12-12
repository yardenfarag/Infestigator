"""Tests for session tokens."""

from game.tokens import hash_token, new_token, token_matches


def test_tokens_are_long_and_different_each_time() -> None:
    """A token is random, so two of them never match and neither is short enough to guess."""
    first, second = new_token(), new_token()

    assert first != second
    assert len(first) >= 40


def test_the_hash_does_not_contain_the_token() -> None:
    """What is stored cannot be used as the token."""
    token = new_token()

    assert token not in hash_token(token)
    assert len(hash_token(token)) == 64  # SHA-256 as hex


def test_the_right_token_matches_its_hash() -> None:
    """The token the player was given opens their game."""
    token = new_token()

    assert token_matches(token, hash_token(token))


def test_another_token_does_not_match() -> None:
    """Someone else's token, or a made-up one, does not open the game."""
    stored = hash_token(new_token())

    assert not token_matches(new_token(), stored)
    assert not token_matches("", stored)
