"""Persist connector state and encrypted credentials for principals."""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from code_mode_gateway.persistence.base import StoreBase
from code_mode_gateway.persistence.crypto import connection_binding
from code_mode_gateway.persistence.models import (
    CatalogDefinition,
    Connection,
    ConnectionSecret,
    Connector,
    Principal,
)

PERSONAL_CONNECTION_METHOD = "personal"
SHARED_CONNECTION_METHOD = "shared"


class RevisionConflictError(ValueError):
    """The user's current connection no longer matches an observed revision."""


@dataclass(frozen=True)
class Credential:
    """Pair a connection record with its decrypted secret material."""

    connection: Connection
    secrets: dict[str, Any] = field(repr=False)

    @property
    def revision(self) -> int:
        """Return the optimistic concurrency revision of the connection."""
        return self.connection.revision


class ConnectionStore(StoreBase):
    """Manage connectors, principal connections, and encrypted credentials."""

    async def get_connector(self, connector_id: str) -> Connector | None:
        """Return a connector record by identifier."""
        return await self.session.get(Connector, connector_id)

    async def list_connectors(self) -> list[Connector]:
        """List connector records in stable identifier order."""
        return list(await self.session.scalars(select(Connector).order_by(Connector.id)))

    async def ensure_connector(self, connector_id: str, *, enabled: bool = True) -> None:
        """Create a connector when it does not already exist."""
        await self.session.execute(
            insert(Connector)
            .values(id=connector_id, enabled=enabled)
            .on_conflict_do_nothing(index_elements=[Connector.id]),
        )

    async def upsert_connector(self, connector_id: str, *, enabled: bool = True) -> Connector:
        """Create or update a connector and return its current record."""
        stmt = (
            insert(Connector)
            .values(id=connector_id, enabled=enabled)
            .on_conflict_do_update(
                index_elements=[Connector.id],
                set_={"enabled": enabled, "updated_at": func.now()},
            )
            .returning(Connector)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def list_connections(self, principal_id: UUID) -> list[Connection]:
        """List a principal's connections in stable connector order."""
        return list(
            await self.session.scalars(
                select(Connection)
                .where(Connection.principal_id == principal_id)
                .order_by(Connection.connector_id),
            ),
        )

    async def active_connection_counts(
        self, connector_ids: Collection[str], *, method: str
    ) -> dict[str, int]:
        """Count active connections for each connector and credential method."""
        if not connector_ids:
            return {}
        stmt = (
            select(Connection.connector_id, func.count())
            .select_from(Connection)
            .join(Connector, Connector.id == Connection.connector_id)
            .join(Principal, Principal.id == Connection.principal_id)
            .where(
                Connection.connector_id.in_(connector_ids),
                Connection.enabled.is_(True),
                Connection.status == "connected",
                Connection.method == method,
                Connector.enabled.is_(True),
                or_(Connector.owner_id.is_(None), Connector.owner_id == Connection.principal_id),
                Principal.suspended_at.is_(None),
            )
            .group_by(Connection.connector_id)
        )
        if method != SHARED_CONNECTION_METHOD:
            stmt = stmt.join(ConnectionSecret, ConnectionSecret.connection_id == Connection.id)
        rows = await self.session.execute(stmt)
        return dict(rows.all())

    async def active_connection_revisions(
        self, principal_id: UUID, connector_ids: Collection[str], *, method: str
    ) -> dict[str, tuple[int, datetime, UUID]]:
        """Return active connection revisions used to invalidate catalog caches."""
        stmt = (
            select(
                Connection.connector_id, Connection.revision, Connector.updated_at, Connection.id
            )
            .select_from(Connection)
            .join(Connector, Connector.id == Connection.connector_id)
            .join(Principal, Principal.id == Connection.principal_id)
            .where(
                Connection.principal_id == principal_id,
                Connection.connector_id.in_(connector_ids),
                Connection.enabled.is_(True),
                Connection.status == "connected",
                Connection.method == method,
                Connector.enabled.is_(True),
                or_(Connector.owner_id.is_(None), Connector.owner_id == principal_id),
                Principal.suspended_at.is_(None),
            )
            .order_by(Connection.connector_id)
        )
        if method != SHARED_CONNECTION_METHOD:
            stmt = stmt.join(ConnectionSecret, ConnectionSecret.connection_id == Connection.id)
        rows = await self.session.execute(stmt)
        return {
            connector_id: (revision, updated_at, connection_id)
            for connector_id, revision, updated_at, connection_id in rows
        }

    async def get_connection(
        self, principal_id: UUID, connector_id: str, *, for_update: bool = False
    ) -> Connection | None:
        """Return a principal connection, optionally locked for update."""
        stmt = select(Connection).where(
            Connection.principal_id == principal_id,
            Connection.connector_id == connector_id,
        )
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(stmt)

    async def read_credential(
        self,
        principal_id: UUID,
        connector_id: str,
        *,
        for_update: bool = False,
        method: str | None = None,
        expected_identity: str | None = None,
    ) -> Credential | None:
        """Decrypt matching personal credentials after optional identity checks."""
        if for_update:
            locked = await self.get_connection(principal_id, connector_id, for_update=True)
            if locked is None:
                return None
        stmt = (
            select(Connection, ConnectionSecret)
            .join(ConnectionSecret)
            .where(
                Connection.principal_id == principal_id,
                Connection.connector_id == connector_id,
                Connection.method != SHARED_CONNECTION_METHOD,
            )
            .execution_options(populate_existing=True)
        )
        if method is not None:
            stmt = stmt.where(Connection.method == method)
        if expected_identity is not None:
            stmt = stmt.join(
                CatalogDefinition, CatalogDefinition.connector_id == Connection.connector_id
            ).where(CatalogDefinition.profile_identity == expected_identity)
        result = (await self.session.execute(stmt)).one_or_none()
        if result is None:
            return None
        connection, record = result
        payload = self.keyring.decrypt(
            record.ciphertext,
            key_id=record.key_id,
            binding=connection_binding(
                connection.id, connection.principal_id, connection.connector_id
            ),
        )
        return Credential(connection, payload)

    async def save_credential(  # noqa: PLR0913
        self,
        principal_id: UUID,
        connector_id: str,
        *,
        method: str,
        secrets: dict[str, Any],
        expires_at: datetime | None = None,
        expected_revision: int | None = None,
        expected_id: UUID | None = None,
    ) -> Connection:
        """Create or replace encrypted credentials with revision protection."""
        if expected_revision is None:
            await self.session.execute(
                insert(Connection)
                .values(
                    id=uuid4(),
                    principal_id=principal_id,
                    connector_id=connector_id,
                    enabled=False,
                    status="connected",
                    method=method,
                )
                .on_conflict_do_nothing(
                    index_elements=[Connection.principal_id, Connection.connector_id],
                ),
            )
        row = await self.get_connection(principal_id, connector_id, for_update=True)
        if (
            row is None
            or (expected_revision is not None and row.revision != expected_revision)
            or (expected_id is not None and row.id != expected_id)
        ):
            raise RevisionConflictError("The user's connection was changed.")
        encrypted = self.keyring.encrypt(
            secrets, binding=connection_binding(row.id, row.principal_id, row.connector_id)
        )
        secret_values = {"ciphertext": encrypted.ciphertext, "key_id": encrypted.key_id}
        await self.session.execute(
            insert(ConnectionSecret)
            .values(connection_id=row.id, **secret_values)
            .on_conflict_do_update(
                index_elements=[ConnectionSecret.connection_id],
                set_=secret_values,
            ),
        )
        stmt = (
            update(Connection)
            .where(Connection.id == row.id)
            .values(
                enabled=row.enabled and row.method == method and row.status == "connected",
                status="connected",
                method=method,
                expires_at=expires_at,
                revision=Connection.revision + 1,
                updated_at=func.now(),
            )
            .returning(Connection)
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def set_connection_enabled(
        self,
        principal_id: UUID,
        connector_id: str,
        enabled: bool,  # noqa: FBT001
        *,
        method: str | None = None,
    ) -> bool:
        """Change a connection's enabled state when its method is eligible."""
        stmt = update(Connection).where(
            Connection.principal_id == principal_id,
            Connection.connector_id == connector_id,
        )
        if enabled:
            stmt = stmt.where(Connection.status == "connected")
            if method == PERSONAL_CONNECTION_METHOD:
                stmt = stmt.where(
                    select(ConnectionSecret.connection_id)
                    .where(ConnectionSecret.connection_id == Connection.id)
                    .exists()
                )
        if method is not None:
            stmt = stmt.where(Connection.method == method)
        connection_id = await self.session.scalar(
            stmt.values(
                enabled=enabled,
                revision=Connection.revision + 1,
                updated_at=func.now(),
            ).returning(Connection.id),
        )
        return connection_id is not None

    async def set_shared_connection_enabled(
        self, principal_id: UUID, connector_id: str, *, enabled: bool
    ) -> None:
        """Enable or disable a shared connection without secret material."""
        if not enabled:
            await self.set_connection_enabled(
                principal_id, connector_id, enabled=False, method=SHARED_CONNECTION_METHOD
            )
            return
        await self.session.execute(
            insert(Connection)
            .values(
                id=uuid4(),
                principal_id=principal_id,
                connector_id=connector_id,
                method=SHARED_CONNECTION_METHOD,
                status="connected",
                enabled=True,
            )
            .on_conflict_do_update(
                index_elements=[Connection.principal_id, Connection.connector_id],
                set_={
                    "enabled": True,
                    "expires_at": None,
                    "method": SHARED_CONNECTION_METHOD,
                    "status": "connected",
                    "revision": Connection.revision + 1,
                    "updated_at": func.now(),
                },
            ),
        )

    async def set_connection_status(
        self,
        principal_id: UUID,
        connector_id: str,
        status: str,
        *,
        expected_revision: int | None = None,
    ) -> bool:
        """Update connection status under an optional expected revision."""
        stmt = update(Connection).where(
            Connection.principal_id == principal_id,
            Connection.connector_id == connector_id,
        )
        if expected_revision is not None:
            stmt = stmt.where(Connection.revision == expected_revision)
        connection_id = await self.session.scalar(
            stmt.values(
                status=status,
                revision=Connection.revision + 1,
                updated_at=func.now(),
            ).returning(Connection.id),
        )
        return connection_id is not None

    async def delete_connection(self, principal_id: UUID, connector_id: str) -> bool:
        """Delete one principal connection and report whether it existed."""
        connection_id = await self.session.scalar(
            delete(Connection)
            .where(Connection.principal_id == principal_id, Connection.connector_id == connector_id)
            .returning(Connection.id),
        )
        return connection_id is not None
