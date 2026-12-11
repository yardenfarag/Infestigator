"""The gateway's HTTP routes.

Two groups:

* Health routes, used by Docker and load balancers. They are never rate limited.
* API routes under ``/api/v1``, used by the web app. They are always rate limited.
"""

import math
from http import HTTPStatus

import structlog
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from infestigator_common import Boundary, BoundaryError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from gateway.rate_limit import TokenBucketLimiter

log = structlog.get_logger(__name__)

health_router = APIRouter(tags=["health"])
api_router = APIRouter(tags=["api"])


async def enforce_rate_limit(request: Request) -> None:
    """Refuse the request with 429 when the client's token bucket is empty.

    FastAPI runs this before every API route (it is attached as a "dependency" in ``app.py``).
    The client is identified by IP address for now; game sessions arrive in step 2.

    If Redis is down the limiter raises ``BoundaryError`` and the request fails with 503. That is
    a deliberate "fail closed" choice: without a working limiter we refuse traffic, because the
    limiter is what protects the paid LLM calls behind this API.

    Raises:
        HTTPException: With status 429 and a ``Retry-After`` header when the client must wait.
        BoundaryError: When Redis cannot be reached.
    """
    limiter: TokenBucketLimiter = request.app.state.rate_limiter
    client_key = request.client.host if request.client else "unknown"
    decision = await limiter.check(client_key)
    if not decision.allowed:
        retry_after = max(1, math.ceil(decision.retry_after_seconds))
        log.warning("rate_limited", client=client_key, retry_after_seconds=retry_after)
        raise HTTPException(
            status_code=HTTPStatus.TOO_MANY_REQUESTS,
            detail="Too many requests. Please slow down.",
            headers={"Retry-After": str(retry_after)},
        )


@health_router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: say the process is up. Checks nothing else, so it stays cheap and honest.

    If this fails, the container should be restarted.
    """
    return {"status": "ok"}


@health_router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    """Readiness: say whether the gateway can do useful work right now.

    It can only when Redis answers. If this fails, the container is fine but should receive no
    traffic until its dependency is back. Restarting it would not help.
    """
    redis: Redis = request.app.state.redis
    try:
        await redis.ping()
    except (RedisError, OSError, TimeoutError) as exc:
        # Deliberately continuing after an error: report "not ready" and log why.
        log.warning("not_ready", error=BoundaryError(Boundary.CACHE, "readyz", exc).formatted)
        return JSONResponse(
            {"status": "not_ready", "checks": {"redis": "unreachable"}},
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
        )
    return JSONResponse({"status": "ready", "checks": {"redis": "ok"}})


@api_router.get("/ping")
async def ping() -> dict[str, str]:
    """Answer "pong". A placeholder API route so the skeleton can be exercised end to end.

    It passes through everything a real route will: correlation ID, rate limiting, error
    formatting. The game routes replace it in step 2.
    """
    return {"message": "pong"}
