"""Alembic's environment script: connects to the database and runs the migrations.

Alembic loads this file itself when a migration command runs. It is never imported by our code.
The database URL and timeout come from ``config.attributes``, filled in by ``game.db.migrate``.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection, text

from game.db.engine import create_engine
from game.db.tables import SCHEMA, Base


def _include_name(name: str | None, type_: str, _parent_names: object) -> bool:
    """Tell Alembic to look only at the ``game`` schema when comparing models to the database."""
    return name == SCHEMA if type_ == "schema" else True


def _run_migrations(connection: Connection) -> None:
    """Run the pending migrations on an open connection.

    The schema is created first, because Alembic keeps its own bookkeeping table
    (``alembic_version``) inside it.
    """
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    connection.commit()
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        version_table_schema=SCHEMA,
        include_schemas=True,
        include_name=_include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _connect_and_migrate() -> None:
    """Open a connection with our usual timeouts and run the migrations on it.

    Alembic's migration code is synchronous. ``run_sync`` lets it use our async connection.
    """
    engine = create_engine(
        context.config.attributes["database_url"], context.config.attributes["timeout_seconds"]
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("Offline migrations (SQL scripts without a database) are not set up.")
asyncio.run(_connect_and_migrate())
