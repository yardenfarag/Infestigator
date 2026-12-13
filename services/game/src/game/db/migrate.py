"""Runs the database migrations.

A migration is a small script that changes the database's structure (creates a table, adds a
column). Alembic runs the ones a database has not seen yet, in order, and records which ones it
ran, so every environment ends up with the same tables.

Run by hand from the repository root::

    uv run python -m game.db.migrate upgrade
    uv run python -m game.db.migrate revision "add lab orders"

The game service also runs ``upgrade`` when it starts.
"""

import argparse
from pathlib import Path
from typing import Final

from alembic import command
from alembic.config import Config
from infestigator_common import Boundary, BoundaryError, configure_logging

from game.settings import GameSettings

MIGRATIONS_DIR: Final = Path(__file__).parent / "migrations"


def alembic_config(database_url: str, timeout_seconds: float) -> Config:
    """Build Alembic's configuration in code, so there is no ``alembic.ini`` to keep in step.

    The database URL and timeout travel in ``attributes``, a plain dictionary Alembic hands to
    ``migrations/env.py``. They do not go through Alembic's ini-style options, where a ``%`` in
    a password would be read as a placeholder.
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["database_url"] = database_url
    config.attributes["timeout_seconds"] = timeout_seconds
    return config


def upgrade_to_head(database_url: str, timeout_seconds: float) -> None:
    """Bring the database up to the newest migration. Does nothing if it is already there.

    Raises:
        BoundaryError: The database cannot be reached or a migration failed.
    """
    try:
        command.upgrade(alembic_config(database_url, timeout_seconds), "head")
    except Exception as exc:
        # Alembic and the driver raise many unrelated error types here, so all are wrapped.
        raise BoundaryError(Boundary.DATABASE, "upgrade_to_head", exc) from exc


def main() -> None:
    """Script entry point: upgrade the database, or create a new migration file."""
    parser = argparse.ArgumentParser(description="Run or create game database migrations.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("upgrade", help="apply every migration the database has not seen")
    revision = commands.add_parser("revision", help="create a migration from model changes")
    revision.add_argument("message", help="short description, used in the file name")
    args = parser.parse_args()

    settings = GameSettings()
    configure_logging("game-migrate", settings.log_level)
    if args.command == "upgrade":
        upgrade_to_head(settings.game_database_url, settings.database_timeout_seconds)
        return
    try:
        command.revision(
            alembic_config(settings.game_database_url, settings.database_timeout_seconds),
            message=args.message,
            autogenerate=True,
        )
    except Exception as exc:
        raise BoundaryError(Boundary.SCRIPT, "main", exc) from exc


if __name__ == "__main__":
    main()
