"""The migrations against a real Postgres started in Docker."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from game.db.engine import create_engine
from game.db.migrate import alembic_config, upgrade_to_head
from game.db.tables import SCHEMA, Base
from sqlalchemy import Connection, text

pytestmark = pytest.mark.integration


def _differences(connection: Connection) -> list[Any]:
    """Return what Alembic would change to make the database match the models."""
    migration_context = MigrationContext.configure(
        connection,
        opts={
            "include_schemas": True,
            "include_name": lambda name, type_, _parents: (
                name == SCHEMA if type_ == "schema" else True
            ),
            "version_table_schema": SCHEMA,
        },
    )
    return list(compare_metadata(migration_context, Base.metadata))


def _run_on_database(postgres_url: str, work: Callable[[Connection], Any]) -> Any:
    """Run a synchronous function on a connection to the test database and return its result."""

    async def run() -> Any:
        """Open a connection, run the work, close everything."""
        engine = create_engine(postgres_url, timeout_seconds=10.0)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(work)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_migrations_and_models_describe_the_same_tables(postgres_url: str) -> None:
    """The tables the migrations create are exactly the tables the models describe.

    The tables are written down twice: once as models (``tables.py``) and once as migrations.
    This test fails when someone changes one and forgets the other.
    """
    differences: list[Any] = _run_on_database(postgres_url, _differences)

    assert differences == []


def test_upgrading_twice_changes_nothing(postgres_url: str) -> None:
    """The service migrates on every start, so migrating an up-to-date database must be safe."""
    upgrade_to_head(postgres_url, timeout_seconds=10.0)

    revision: str = _run_on_database(
        postgres_url,
        lambda connection: connection.execute(
            text(f"SELECT version_num FROM {SCHEMA}.alembic_version")
        ).scalar_one(),
    )

    newest = ScriptDirectory.from_config(alembic_config(postgres_url, 10.0)).get_current_head()
    assert revision == newest
