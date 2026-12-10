"""Configure PostgreSQL sessions, transactions, locks, and audit storage."""

import os
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from code_mode_gateway.persistence.accounts import AccountStore
from code_mode_gateway.persistence.catalog import CatalogStore
from code_mode_gateway.persistence.connections import ConnectionStore
from code_mode_gateway.persistence.crypto import FernetKeyring
from code_mode_gateway.persistence.models import AuditEvent
from code_mode_gateway.persistence.tokens import McpTokenStore

SCHEMA_REVISION = "20261206_01"
_EVENT = re.compile(r"[a-z][a-z0-9._-]{0,63}\Z")
_OUTCOME = re.compile(r"[a-z][a-z0-9._-]{0,31}\Z")


def database_url_from_env() -> str:
    """Read the PostgreSQL URL from its configured file or environment value."""
    filename = os.getenv("CODEMODE_DATABASE_URL_FILE")
    url = (
        Path(filename).read_text(encoding="utf-8").strip()
        if filename
        else os.getenv("CODEMODE_DATABASE_URL", "")
    )
    if not url:
        raise RuntimeError("The database URL is required.")
    return url


def postgres_url(url: str) -> str:
    """Normalize and validate a PostgreSQL URL for asynchronous SQLAlchemy."""
    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql":
        raise ValueError("A PostgreSQL database URL is required.")
    if parsed.drivername in {"postgresql", "postgresql+psycopg"}:
        parsed = parsed.set(drivername="postgresql+psycopg")
    elif parsed.drivername != "postgresql+asyncpg":
        raise ValueError("An asynchronous PostgreSQL driver is required.")
    return parsed.render_as_string(hide_password=False)


class Store(AccountStore, McpTokenStore, ConnectionStore, CatalogStore):
    """Combine transactional persistence capabilities behind one session."""

    async def audit(
        self,
        principal_id: UUID | None,
        action: str,
        *,
        connector_id: str | None = None,
        outcome: str = "ok",
        target_principal_id: UUID | None = None,
    ) -> None:
        """Append a symbolic, non-sensitive administrative audit event."""
        if (
            not _EVENT.fullmatch(action)
            or not _OUTCOME.fullmatch(outcome)
            or (connector_id is not None and not _OUTCOME.fullmatch(connector_id))
        ):
            raise ValueError("Audit events accept symbolic labels only.")
        await self.session.execute(
            insert(AuditEvent)
            .inline()
            .values(
                principal_id=principal_id,
                target_principal_id=target_principal_id,
                connector_id=connector_id,
                action=action,
                outcome=outcome,
            ),
        )

    async def list_audit(self, limit: int = 100) -> list[AuditEvent]:
        """Return the most recent audit events within a bounded limit."""
        return list(
            await self.session.scalars(
                select(AuditEvent)
                .order_by(AuditEvent.created_at.desc())
                .limit(max(1, min(500, limit))),
            ),
        )


class Database:
    """Own the asynchronous PostgreSQL engine and transactional stores."""

    def __init__(self, database_url: str, keyring: FernetKeyring | None = None) -> None:
        """Initialize a bounded connection pool and optional secret keyring."""
        self._engine = create_async_engine(
            postgres_url(database_url),
            pool_pre_ping=True,
            pool_timeout=5,
            pool_size=5,
            max_overflow=5,
            hide_parameters=True,
        )
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)
        self.keyring = keyring

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        """Yield a session without implicitly opening a transaction."""
        async with self._sessions() as session:
            yield session

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[Store]:
        """Yield a combined store inside an atomic transaction."""
        async with self._sessions.begin() as session:
            yield Store(session, self.keyring)

    async def check(self) -> None:
        """Verify that PostgreSQL is reachable at the required schema revision."""
        async with self._sessions() as session:
            revision = await session.scalar(text("SELECT version_num FROM alembic_version"))
            if revision != SCHEMA_REVISION:
                raise RuntimeError("The database schema is not ready.")

    @asynccontextmanager
    async def advisory_lock(self, job_id: int) -> AsyncGenerator[None]:
        """Hold a process-independent PostgreSQL advisory lock for a job."""
        async with self._engine.connect() as connection:
            await connection.execution_options(isolation_level="AUTOCOMMIT")
            params = {"job_id": job_id}
            acquired = await connection.scalar(text("SELECT pg_try_advisory_lock(:job_id)"), params)
            if not acquired:
                raise RuntimeError("This database maintenance job is already running.")
            try:
                yield
            finally:
                await connection.execute(text("SELECT pg_advisory_unlock(:job_id)"), params)

    async def close(self) -> None:
        """Dispose of every pooled database connection."""
        await self._engine.dispose()
