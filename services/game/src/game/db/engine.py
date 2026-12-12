"""Creates the connection pool to Postgres, with a timeout on everything."""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def create_engine(database_url: str, timeout_seconds: float) -> AsyncEngine:
    """Create the engine: SQLAlchemy's connection pool plus its knowledge of the database.

    One timeout value bounds three different waits:

    * ``pool_timeout``: waiting for a free connection from the pool.
    * ``timeout``: opening a new connection to Postgres (an asyncpg option).
    * ``command_timeout``: running one statement, including waiting for a row lock (asyncpg).

    ``pool_pre_ping`` checks a pooled connection is still alive before using it, so a Postgres
    restart costs one reconnect instead of one failed request.
    """
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        pool_timeout=timeout_seconds,
        connect_args={"timeout": timeout_seconds, "command_timeout": timeout_seconds},
    )
