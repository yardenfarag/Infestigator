"""Builds the game service's FastAPI application."""

import random
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx2
import structlog
from fastapi import FastAPI
from infestigator_common.web import RequestContextMiddleware, register_error_handlers
from sqlalchemy.ext.asyncio import async_sessionmaker

from game.agents.game_master import GameMasterAgent
from game.agents.guardrails import Guardrails
from game.agents.narrator import Narrator
from game.agents.patient import PatientAgent
from game.content import load_content
from game.db.engine import create_engine
from game.labs import CaseFileLabResults
from game.llm import LlmClient, OpenRouterClient, models
from game.routes import game_router, health_router, register_game_error_handlers
from game.service import CasePicker, GameService
from game.settings import GameSettings
from game.store import SessionStore

log = structlog.get_logger(__name__)


def create_app(
    settings: GameSettings | None = None,
    *,
    pick_case: CasePicker | None = None,
    llm: LlmClient | None = None,
) -> FastAPI:
    """Create the application.

    Args:
        settings: Settings to use. When omitted they are read from environment variables.
        pick_case: How to choose the case of a new game. Tests pass a fixed choice; the real
            service leaves it out and gets a random one.
        llm: The language-model client to use. Tests pass a scripted one; the real service
            leaves it out and gets the OpenRouter client when an API key is configured, and
            no client (agents switched off) when it is not.
    """
    resolved = settings or GameSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Load the content, open the database pool and the model client; close both at the end.

        Broken content stops the service here, before it takes a single request.
        """
        content = load_content(resolved.content_dir)
        engine = create_engine(resolved.game_database_url, resolved.database_timeout_seconds)
        # expire_on_commit=False: keep loaded values readable after the transaction ends,
        # instead of reloading them from the database on next access.
        store = SessionStore(async_sessionmaker(engine, expire_on_commit=False))
        guardrails = Guardrails(content)

        # AsyncExitStack: a list of things to close, closed in reverse order when the block
        # ends. It lets us open the HTTP client only when there is a key to use it with.
        async with AsyncExitStack() as stack:
            stack.push_async_callback(engine.dispose)
            client = llm
            if client is None and resolved.openrouter_api_key is not None:
                http = await stack.enter_async_context(
                    httpx2.AsyncClient(timeout=resolved.llm_timeout_seconds)
                )
                client = OpenRouterClient(
                    http,
                    resolved.openrouter_api_key.get_secret_value(),
                    resolved.openrouter_base_url,
                )
            narrator = Narrator(
                content,
                store,
                guardrails,
                resolved.session_token_budget,
                resolved.llm_deadline_seconds,
                patient=PatientAgent(client, guardrails, models.PATIENT) if client else None,
                game_master=GameMasterAgent(client, content, models.GAME_MASTER)
                if client
                else None,
            )
            app.state.service = GameService(
                content, store, CaseFileLabResults(content), narrator, pick_case or random.choice
            )
            log.info("game_service_started", cases=len(content.cases), agents=client is not None)
            try:
                yield
            finally:
                log.info("game_service_stopped")

    app = FastAPI(title="Infestigator Game Service", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    register_game_error_handlers(app)
    app.include_router(health_router)
    app.include_router(game_router)
    return app
