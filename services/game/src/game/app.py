"""Builds the game service's FastAPI application."""

import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from infestigator_common.web import RequestContextMiddleware, register_error_handlers
from sqlalchemy.ext.asyncio import async_sessionmaker

from game.content import load_content
from game.db.engine import create_engine
from game.labs import CaseFileLabResults
from game.routes import game_router, health_router, register_game_error_handlers
from game.service import CasePicker, GameService
from game.settings import GameSettings
from game.store import SessionStore

log = structlog.get_logger(__name__)


def create_app(
    settings: GameSettings | None = None, *, pick_case: CasePicker | None = None
) -> FastAPI:
    """Create the application.

    Args:
        settings: Settings to use. When omitted they are read from environment variables.
        pick_case: How to choose the case of a new game. Tests pass a fixed choice; the real
            service leaves it out and gets a random one.
    """
    resolved = settings or GameSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Load the content and open the database pool at startup; close the pool at shutdown.

        Broken content stops the service here, before it takes a single request.
        """
        content = load_content(resolved.content_dir)
        engine = create_engine(resolved.game_database_url, resolved.database_timeout_seconds)
        # expire_on_commit=False: keep loaded values readable after the transaction ends,
        # instead of reloading them from the database on next access.
        store = SessionStore(async_sessionmaker(engine, expire_on_commit=False))
        labs = CaseFileLabResults(content)
        app.state.service = GameService(content, store, labs, pick_case or random.choice)
        log.info("game_service_started", cases=len(content.cases))
        try:
            yield
        finally:
            await engine.dispose()
            log.info("game_service_stopped")

    app = FastAPI(title="Infestigator Game Service", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    register_game_error_handlers(app)
    app.include_router(health_router)
    app.include_router(game_router)
    return app
