"""Entry point: ``python -m game`` migrates the database and starts the web server."""

from typing import Final

import uvicorn
from infestigator_common import configure_logging

from game.app import create_app
from game.db.migrate import upgrade_to_head
from game.settings import GameSettings

HOST: Final = "0.0.0.0"  # listen on all interfaces, as a container must
GRACEFUL_SHUTDOWN_SECONDS: Final = 20


def main() -> None:
    """Configure logging, bring the database up to date, and serve until told to stop.

    Migrating at startup means a new version of the service brings its own tables with it. That
    is fine while one copy of the service runs. With several copies starting at once, the
    migration would move to a separate step that runs once before any of them.
    """
    settings = GameSettings()
    configure_logging("game", settings.log_level)
    upgrade_to_head(settings.game_database_url, settings.database_timeout_seconds)
    uvicorn.run(
        create_app(settings),
        host=HOST,
        port=settings.game_port,
        # None: uvicorn keeps its hands off logging, so its lines use our JSON setup.
        log_config=None,
        # Our middleware already logs each request once, with the correlation ID.
        access_log=False,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
    )


if __name__ == "__main__":
    main()
