"""Session tokens: the secret that proves a request comes from the player who started the game.

The token is shown to the player once, when the game starts. Only its hash is stored, so someone
who can read the database cannot take over a game.
"""

import hashlib
import hmac
import secrets
from typing import Final

TOKEN_BYTES: Final = 32
"""Random bytes in a token. 32 bytes is 256 bits, far beyond guessing."""


def new_token() -> str:
    """Return a fresh random token, safe to put in a header or a URL."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """Return the SHA-256 hash of a token, as hex.

    A fast hash is enough here. Slow password hashes exist to protect short, guessable secrets;
    this token is long and random, so it cannot be guessed however fast the hash is.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_matches(token: str, expected_hash: str) -> bool:
    """Return whether a token hashes to the stored hash.

    ``hmac.compare_digest`` takes the same time whether the values differ at the first character
    or the last, so the time a wrong token takes tells an attacker nothing.
    """
    return hmac.compare_digest(hash_token(token), expected_hash)
