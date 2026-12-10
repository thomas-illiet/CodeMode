"""Migrate PostgreSQL using the dedicated owner connection."""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from code_mode_gateway.persistence.database import database_url_from_env, postgres_url
from code_mode_gateway.persistence.models import Base


def run_migrations(connection: Connection) -> None:
    """Run pending Alembic revisions on an existing owner connection."""
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    """Create the asynchronous owner connection and run online migrations."""
    engine = create_async_engine(
        postgres_url(database_url_from_env()), poolclass=NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        dialect_name="postgresql",
        target_metadata=Base.metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
