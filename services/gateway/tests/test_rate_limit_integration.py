"""Rate limiting and readiness against a real Redis started in Docker."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from gateway.app import create_app
from gateway.rate_limit import TokenBucketLimiter
from gateway.settings import GatewaySettings
from redis.asyncio import Redis

pytestmark = pytest.mark.integration


@pytest.fixture
def anyio_backend() -> str:
    """Run the async tests in this file on asyncio."""
    return "asyncio"


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    """A Redis client for one test, closed afterwards."""
    client = Redis.from_url(redis_url, socket_timeout=2, decode_responses=True)
    yield client
    await client.aclose()


def unique_client() -> str:
    """Return a client key no other test uses, so tests do not share a bucket."""
    return f"test-client-{uuid4()}"


@pytest.mark.anyio
async def test_burst_is_allowed_then_refused(redis: Redis) -> None:
    """A client may spend a full bucket at once, and is refused on the next request."""
    limiter = TokenBucketLimiter(redis, capacity=3, refill_per_minute=1)
    client = unique_client()

    decisions = [await limiter.check(client) for _ in range(4)]

    assert [d.allowed for d in decisions] == [True, True, True, False]
    assert [d.remaining for d in decisions] == [2, 1, 0, 0]
    # One token per minute, so the wait for the next token is close to 60 seconds.
    assert 55 <= decisions[3].retry_after_seconds <= 60


@pytest.mark.anyio
async def test_tokens_refill_over_time(redis: Redis) -> None:
    """After waiting, a refused client is served again."""
    # 600 per minute is one token every 0.1 seconds.
    limiter = TokenBucketLimiter(redis, capacity=1, refill_per_minute=600)
    client = unique_client()

    assert (await limiter.check(client)).allowed
    assert not (await limiter.check(client)).allowed
    await asyncio.sleep(0.25)
    assert (await limiter.check(client)).allowed


@pytest.mark.anyio
async def test_bucket_never_holds_more_than_its_capacity(redis: Redis) -> None:
    """Idle time does not let a client save up more than one full bucket."""
    limiter = TokenBucketLimiter(redis, capacity=2, refill_per_minute=6000)
    client = unique_client()

    await limiter.check(client)
    await asyncio.sleep(0.2)  # long enough to refill 20 tokens, if there were no cap
    decisions = [await limiter.check(client) for _ in range(3)]

    assert [d.allowed for d in decisions][:2] == [True, True]
    assert decisions[0].remaining == 1


@pytest.mark.anyio
async def test_clients_have_separate_buckets(redis: Redis) -> None:
    """One client running out of tokens does not affect another."""
    limiter = TokenBucketLimiter(redis, capacity=1, refill_per_minute=1)
    greedy, polite = unique_client(), unique_client()

    assert (await limiter.check(greedy)).allowed
    assert not (await limiter.check(greedy)).allowed
    assert (await limiter.check(polite)).allowed


@pytest.mark.anyio
async def test_concurrent_requests_cannot_overspend_the_bucket(redis: Redis) -> None:
    """Fifty requests at the same instant get exactly as many tokens as the bucket holds.

    This is the reason the check is a Lua script: without atomicity, requests racing each other
    could each read the same token count and all be served.
    """
    limiter = TokenBucketLimiter(redis, capacity=10, refill_per_minute=1)
    client = unique_client()

    decisions = await asyncio.gather(*(limiter.check(client) for _ in range(50)))

    assert sum(d.allowed for d in decisions) == 10


@pytest.mark.anyio
async def test_idle_buckets_expire(redis: Redis) -> None:
    """A bucket gets a time to live, so Redis cleans up clients that went away."""
    limiter = TokenBucketLimiter(redis, capacity=5, refill_per_minute=60)
    client = unique_client()

    await limiter.check(client)

    # Refilling 5 tokens at 1 per second takes 5 seconds; the lifetime is twice that.
    assert 9_000 < await redis.pttl(f"ratelimit:{client}") <= 10_100


@pytest.fixture
def api(redis_url: str, make_settings: Callable[..., GatewaySettings]) -> Iterator[TestClient]:
    """The whole app against the real Redis, with a small bucket so limits are easy to hit."""
    app = create_app(make_settings(redis_url, per_minute=1, burst=2))
    with TestClient(app) as test_client:
        yield test_client


def test_readyz_is_ready_when_redis_answers(api: TestClient) -> None:
    """Readiness succeeds and names the dependency it checked."""
    response = api.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"redis": "ok"}}


def test_api_returns_429_with_retry_after_when_the_bucket_is_empty(
    api: TestClient, redis_url: str
) -> None:
    """Through HTTP: two requests pass, the third gets 429, a wait hint and the error shape."""
    asyncio.run(_delete_bucket(redis_url, "testclient"))

    statuses = [api.get("/api/v1/ping").status_code for _ in range(2)]
    refused = api.get("/api/v1/ping")

    assert statuses == [200, 200]
    assert refused.status_code == 429
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert refused.json()["error"]["code"] == "rate_limited"
    assert refused.json()["error"]["correlation_id"] == refused.headers["X-Correlation-ID"]


def test_health_routes_are_never_rate_limited(api: TestClient, redis_url: str) -> None:
    """Health checks keep working however often they are called."""
    asyncio.run(_delete_bucket(redis_url, "testclient"))

    statuses = {api.get("/healthz").status_code for _ in range(10)}

    assert statuses == {200}


async def _delete_bucket(redis_url: str, client_key: str) -> None:
    """Remove one client's bucket so a test starts from a full one."""
    client = Redis.from_url(redis_url, socket_timeout=2)
    try:
        await client.delete(f"ratelimit:{client_key}")
    finally:
        await client.aclose()
