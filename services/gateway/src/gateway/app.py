"""Builds the gateway's FastAPI application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
import structlog
from fastapi import Depends, FastAPI
from infestigator_common.web import RequestContextMiddleware, register_error_handlers
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

from gateway.game_client import GameClient
from gateway.rate_limit import TokenBucketLimiter
from gateway.routes import (
    api_router,
    enforce_rate_limit,
    health_router,
    register_gateway_error_handlers,
)
from gateway.settings import GatewaySettings

log = structlog.get_logger(__name__)


def create_app(
    settings: GatewaySettings | None = None,
    *,
    game_transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create the application.

    This is an "application factory": a function that builds the app, instead of a module-level
    global. Tests call it with their own settings (for example a throwaway Redis), and the real
    service calls it with settings read from the environment.

    Args:
        settings: Settings to use. When omitted they are read from environment variables.
        game_transport: How requests to the game service are carried. Tests pass a fake that
            answers in memory; the real service leaves it out and uses the network.
    """
    resolved = settings or GatewaySettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Open shared resources at startup and close them at shutdown.

        Code before ``yield`` runs once when the server starts, code after it runs once when the
        server stops. On shutdown the web server first lets in-flight requests finish, then runs
        the code after ``yield``, so Redis is only closed when nothing is using it any more.
        """
        redis = Redis.from_url(
            resolved.redis_url,
            socket_timeout=resolved.redis_timeout_seconds,
            socket_connect_timeout=resolved.redis_timeout_seconds,
            # The client retries failed commands with growing pauses by default. A rate limiter
            # sits in front of every request, so when Redis is down we want to fail at once.
            retry=Retry(NoBackoff(), retries=0),
            decode_responses=True,
        )
        app.state.redis = redis
        app.state.rate_limiter = TokenBucketLimiter(
            redis,
            capacity=resolved.gateway_rate_limit_burst,
            refill_per_minute=resolved.gateway_rate_limit_per_minute,
        )
        # A second, much smaller bucket per game session, for the requests that cost money.
        app.state.question_limiter = TokenBucketLimiter(
            redis,
            capacity=resolved.gateway_question_rate_limit_burst,
            refill_per_minute=resolved.gateway_question_rate_limit_per_minute,
        )
        # One HTTP client for the life of the service: it keeps connections to the game service
        # open between requests, so a request does not pay for a new connection each time.
        game_http = httpx2.AsyncClient(
            base_url=resolved.game_service_url,
            timeout=resolved.game_service_timeout_seconds,
            transport=game_transport,
        )
        app.state.game = GameClient(game_http)
        log.info("gateway_started", game_service_url=resolved.game_service_url)
        try:
            yield
        finally:
            await game_http.aclose()
            await redis.aclose()
            log.info("gateway_stopped")

    app = FastAPI(title="Infestigator Gateway", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    register_gateway_error_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router, prefix="/api/v1", dependencies=[Depends(enforce_rate_limit)])
    return app
