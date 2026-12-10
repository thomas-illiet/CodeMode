"""Persist managed and private connector catalog definitions and secrets."""

from collections.abc import Sequence
from enum import Enum
from uuid import UUID

from sqlalchemy import and_, case, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import RowMapping

from code_mode_gateway.persistence.base import StoreBase
from code_mode_gateway.persistence.connections import (
    PERSONAL_CONNECTION_METHOD,
    SHARED_CONNECTION_METHOD,
)
from code_mode_gateway.persistence.crypto import SecretUnavailableError, catalog_binding
from code_mode_gateway.persistence.models import (
    CatalogDefinition,
    CatalogImportRecord,
    CatalogSecret,
    Connection,
    Connector,
    Principal,
)


class _CatalogScope(Enum):
    """Represent the sentinel scope that includes every connector owner."""

    ALL = "all"


class CatalogStore(StoreBase):
    """Manage catalog definitions, ownership, identifiers, and credentials."""

    async def catalog_definitions(
        self, *, owner_id: UUID | _CatalogScope | None = _CatalogScope.ALL
    ) -> list[tuple[CatalogDefinition, Connector]]:
        """List catalog definitions within an optional owner scope."""
        query = select(CatalogDefinition, Connector).join(Connector)
        if owner_id is not _CatalogScope.ALL:
            query = query.where(Connector.owner_id == owner_id)
        rows = await self.session.execute(query.order_by(CatalogDefinition.connector_id))
        return [(row.CatalogDefinition, row.Connector) for row in rows]

    async def user_catalog_entries(self) -> Sequence[RowMapping]:
        """List private connectors with their owners and effective state."""
        connection_method = case(
            (CatalogDefinition.authentication.is_(None), SHARED_CONNECTION_METHOD),
            else_=PERSONAL_CONNECTION_METHOD,
        )
        enabled = and_(
            Connector.enabled.is_(True),
            CatalogDefinition.archived.is_(False),
            Principal.suspended_at.is_(None),
            Connection.enabled.is_(True),
            Connection.status == "connected",
            Connection.method == connection_method,
        )
        query = (
            select(
                Connector.id,
                CatalogDefinition.label,
                CatalogDefinition.description,
                CatalogDefinition.tags,
                CatalogDefinition.icon,
                CatalogDefinition.archived,
                enabled.label("enabled"),
                Principal.id.label("owner_id"),
                Principal.display_name.label("owner_name"),
                Principal.email.label("owner_email"),
            )
            .join_from(Connector, CatalogDefinition)
            .join(Principal, Principal.id == Connector.owner_id)
            .outerjoin(
                Connection,
                and_(
                    Connection.connector_id == Connector.id, Connection.principal_id == Principal.id
                ),
            )
            .order_by(func.lower(CatalogDefinition.label), Connector.id)
        )
        return (await self.session.execute(query)).mappings().all()

    async def user_catalog_definition(
        self, connector_id: str
    ) -> tuple[CatalogDefinition, Connector] | None:
        """Return one user-owned catalog definition without locking it."""
        query = (
            select(CatalogDefinition, Connector)
            .join(Connector)
            .where(
                CatalogDefinition.connector_id == connector_id,
                Connector.owner_id.is_not(None),
            )
        )
        row = (await self.session.execute(query)).one_or_none()
        return (row.CatalogDefinition, row.Connector) if row is not None else None

    async def lock_catalog_definition(
        self, connector_id: str, *, owner_id: UUID | _CatalogScope | None = _CatalogScope.ALL
    ) -> tuple[CatalogDefinition, Connector] | None:
        """Lock and return a catalog definition within an owner scope."""
        query = (
            select(CatalogDefinition, Connector)
            .join(Connector)
            .where(CatalogDefinition.connector_id == connector_id)
        )
        if owner_id is not _CatalogScope.ALL:
            query = query.where(Connector.owner_id == owner_id)
        locked = query.with_for_update().execution_options(populate_existing=True)
        row = (await self.session.execute(locked)).one_or_none()
        return (row.CatalogDefinition, row.Connector) if row is not None else None

    async def lock_private_owner(self, owner_id: UUID, *, allow_suspended: bool = False) -> bool:
        """Lock a private-connector owner when eligible for catalog changes."""
        query = select(Principal.id).where(Principal.id == owner_id)
        if not allow_suspended:
            query = query.where(Principal.suspended_at.is_(None))
        owner = await self.session.scalar(query.with_for_update())
        return owner is not None

    async def insert_catalog_definition(
        self,
        connector_id: str,
        values: dict[str, object],
        *,
        enabled: bool,
        owner_id: UUID | None = None,
        seed: bool = False,
    ) -> bool:
        """Reserve an identifier and insert a new catalog definition."""
        if not await self._reserve_catalog_id(connector_id):
            return False
        await self._insert_catalog_rows(
            connector_id, values, enabled=enabled, owner_id=owner_id, seed=seed
        )
        return True

    async def _reserve_catalog_id(self, connector_id: str) -> bool:
        """Permanently reserve a connector identifier once."""
        imported = await self.session.scalar(
            insert(CatalogImportRecord)
            .values(connector_id=connector_id)
            .on_conflict_do_nothing(index_elements=[CatalogImportRecord.connector_id])
            .returning(CatalogImportRecord.connector_id)
        )
        return imported is not None

    async def _insert_catalog_rows(
        self,
        connector_id: str,
        values: dict[str, object],
        *,
        enabled: bool,
        owner_id: UUID | None,
        seed: bool = False,
    ) -> None:
        """Insert the connector and catalog-definition rows."""
        connector = insert(Connector).values(id=connector_id, enabled=enabled, owner_id=owner_id)
        if seed:
            connector = connector.on_conflict_do_nothing(index_elements=[Connector.id])
        await self.session.execute(connector)
        await self.session.execute(
            insert(CatalogDefinition).values(connector_id=connector_id, **values)
        )

    async def replace_catalog_definition(
        self,
        current: Connector,
        connector_id: str,
        values: dict[str, object],
        *,
        enabled: bool,
    ) -> bool:
        """Replace a catalog definition while preserving its owner."""
        previous_id, owner_id = current.id, current.owner_id
        if connector_id != previous_id and not await self._reserve_catalog_id(connector_id):
            return False
        await self.delete_catalog_connector(previous_id)
        await self._insert_catalog_rows(connector_id, values, enabled=enabled, owner_id=owner_id)
        return True

    async def read_catalog_credentials(
        self, connector_id: str, *, expected_identity: str | None = None
    ) -> dict[str, str] | None:
        """Decrypt shared catalog credentials after optional identity checks."""
        query = (
            select(CatalogSecret)
            .join(CatalogDefinition)
            .join(Connector)
            .where(
                CatalogSecret.connector_id == connector_id,
                CatalogDefinition.authentication["scope"].astext == "shared",
                Connector.owner_id.is_(None),
            )
        )
        if expected_identity is not None:
            query = query.where(CatalogDefinition.profile_identity == expected_identity)
        record = await self.session.scalar(query)
        if record is None:
            return None
        payload = self.keyring.decrypt(
            record.ciphertext, key_id=record.key_id, binding=catalog_binding(connector_id)
        )
        if any(not isinstance(value, str) for value in payload.values()):
            raise SecretUnavailableError("The stored connector credentials are invalid.")
        return payload

    async def save_catalog_credentials(self, connector_id: str, payload: dict[str, str]) -> None:
        """Encrypt and upsert shared credentials for a catalog connector."""
        encrypted = self.keyring.encrypt(payload, binding=catalog_binding(connector_id))
        values = {"ciphertext": encrypted.ciphertext, "key_id": encrypted.key_id}
        await self.session.execute(
            insert(CatalogSecret)
            .values(connector_id=connector_id, **values)
            .on_conflict_do_update(index_elements=[CatalogSecret.connector_id], set_=values)
        )

    async def delete_catalog_connector(self, connector_id: str) -> None:
        """Delete a connector and its cascading catalog state."""
        await self.session.execute(delete(Connector).where(Connector.id == connector_id))
