"""Shared test helpers for the gateway.

pytest loads a file named ``conftest.py`` automatically and makes its fixtures available to every
test in the same folder. A fixture is a function that prepares something a test needs; a test
asks for it simply by naming it as a parameter.
"""

from collections.abc import Callable, Iterator

import pytest
from gateway.settings import GatewaySettings
from testcontainers.community.redis import RedisContainer

SettingsFactory = Callable[..., GatewaySettings]


def _make_settings(
    redis_url: str,
    *,
    per_minute: int = 60,
    burst: int = 20,
    timeout_seconds: float = 2.0,
    questions_per_minute: int = 6,
    question_burst: int = 3,
) -> GatewaySettings:
    """Build gateway settings for a test, without reading any environment variables."""
    return GatewaySettings(
        log_level="INFO",
        redis_url=redis_url,
        redis_timeout_seconds=timeout_seconds,
        gateway_rate_limit_per_minute=per_minute,
        gateway_rate_limit_burst=burst,
        gateway_question_rate_limit_per_minute=questions_per_minute,
        gateway_question_rate_limit_burst=question_burst,
        # Tests replace the network with a fake game service, so this address is never called.
        game_service_url="http://game.test",
        game_service_timeout_seconds=2.0,
        _env_file=None,
    )


@pytest.fixture
def make_settings() -> SettingsFactory:
    """Give tests a function that builds settings: ``make_settings(redis_url, burst=2)``."""
    return _make_settings


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    """Start a real Redis in Docker for the whole test run and return its URL.

    ``scope="session"`` means one container is shared by all tests, because starting one takes a
    couple of seconds. Tests stay independent by using different client keys or flushing Redis.
    The container is removed when the ``with`` block ends, even if tests fail.
    """
    with RedisContainer("redis:8.6-alpine") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(6379)
        yield f"redis://{host}:{port}/0"
