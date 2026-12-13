"""Shared test helpers for the game service."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from game.content import Content, load_content
from game.db.migrate import upgrade_to_head
from game.settings import GameSettings
from testcontainers.community.postgres import PostgresContainer

CONTENT_DIR = Path(__file__).resolve().parents[3] / "content"

SettingsFactory = Callable[..., GameSettings]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Let tests marked ``needs_rules`` fail quietly while the game rules are not written.

    ``game/rules.py`` is Yarden's to implement. Until then its functions raise
    ``NotImplementedError``, and every test that reaches them would fail. This hook, which pytest
    calls once after collecting the tests, tells pytest to expect exactly that error from those
    tests and report them as "xfailed", so the run stays green.

    Once a rule function exists, its tests run for real: a correct implementation passes
    (reported as "xpassed" until the marker is removed) and a wrong one fails.
    """
    for item in items:
        if item.get_closest_marker("needs_rules") is not None:
            item.add_marker(
                pytest.mark.xfail(
                    raises=NotImplementedError, reason="game/rules.py is not implemented yet"
                )
            )


def _make_settings(
    database_url: str, *, timeout_seconds: float = 5.0, token_budget: int = 60_000
) -> GameSettings:
    """Build game settings for a test, without reading any environment variables.

    There is no API key, so no test can call a real language model by accident. Tests that need
    agents pass a scripted model client to ``create_app``.
    """
    return GameSettings(
        log_level="INFO",
        game_database_url=database_url,
        database_timeout_seconds=timeout_seconds,
        game_port=8082,
        content_dir=CONTENT_DIR,
        openrouter_api_key=None,
        openrouter_base_url="http://openrouter.invalid/api/v1",
        llm_timeout_seconds=5.0,
        llm_deadline_seconds=5.0,
        session_token_budget=token_budget,
        _env_file=None,
    )


@pytest.fixture
def make_settings() -> SettingsFactory:
    """Give tests a function that builds settings: ``make_settings(url, timeout_seconds=1)``."""
    return _make_settings


@pytest.fixture(scope="session")
def content() -> Content:
    """Load the real content files once for the whole test run."""
    return load_content(CONTENT_DIR)


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    """Start a real Postgres in Docker, create the game's tables in it, and return its URL.

    One container serves the whole test run. Tests stay independent because each one starts its
    own game session.
    """
    with PostgresContainer("postgres:17-alpine", driver="asyncpg") as container:
        url = container.get_connection_url()
        upgrade_to_head(url, timeout_seconds=10.0)
        yield url
