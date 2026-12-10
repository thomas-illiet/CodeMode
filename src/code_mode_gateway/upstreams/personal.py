"""Manage personal and shared connector access to approved upstream tools."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from code_mode_gateway.catalog.published import (
    CatalogConflictError,
    CatalogNotFoundError,
    PublishedCatalog,
    _profile_identity,
)
from code_mode_gateway.catalog.selection import discover_tools, validated_readonly_tools
from code_mode_gateway.catalog.web_auth import CredentialInputError, credential_payload
from code_mode_gateway.persistence import RevisionConflictError
from code_mode_gateway.persistence.connections import (
    PERSONAL_CONNECTION_METHOD,
    SHARED_CONNECTION_METHOD,
)
from code_mode_gateway.upstreams.client import connect, resolve_upstream_token
from code_mode_gateway.upstreams.managed_auth import ManagedAuthResolver

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from mcp_types import Tool

    from code_mode_gateway.catalog.access import ConnectorRevision
    from code_mode_gateway.catalog.config import ConnectorIcon, CredentialMode, Manifest, Upstream
    from code_mode_gateway.catalog.selection import DiscoveredTool, ValidatedTool
    from code_mode_gateway.catalog.web_auth import CredentialInput
    from code_mode_gateway.persistence.database import Database, Store
    from code_mode_gateway.persistence.models import Connection, Connector
    from code_mode_gateway.upstreams.managed_auth import PreparedCredentials


class ConnectorError(ValueError):
    """A connector action failed safely and may be reported to the portal."""


MAX_PERSONAL_TOKEN_LENGTH = 8192


@dataclass(frozen=True)
class ConnectorView:
    """Describe connector state exposed to a portal user."""

    id: str
    label: str
    globally_enabled: bool
    enabled: bool
    status: str
    credential_mode: CredentialMode = "personal"
    description: str = ""
    active_count: int | None = None
    tags: tuple[str, ...] = ()
    icon: ConnectorIcon | None = None
    authentication_method: Literal["bearer", "oauth", "mtls"] | None = None
    private_connector: bool = False


@dataclass(frozen=True)
class _UpstreamTools:
    """Keep MCP metadata and its bearer available for safe catalog projection."""

    tools: tuple[Tool, ...] = field(repr=False)
    secret: str | None = field(repr=False)


@dataclass(frozen=True)
class ConnectorCatalog:
    """Group connector state with its currently discoverable tools."""

    connector: ConnectorView
    status: Literal["ready", "inactive", "unavailable"]
    tools: tuple[DiscoveredTool, ...] = ()


@dataclass(frozen=True)
class CatalogProbe:
    """Summarize an administrative or private connector connectivity probe."""

    status: Literal["ready", "unavailable", "personal"]
    tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConnectorCredential:
    """Carry decrypted connector material with the revisions that bind it."""

    token: str | None = field(repr=False)
    revision: int
    global_revision: datetime
    connection_id: UUID | None = field(default=None, repr=False)
    material: dict[str, str] | None = field(default=None, repr=False)
    binding: str | None = field(default=None, repr=False)


def _status(connection: Connection | None) -> str:
    """Return a portal-safe status for a personal connection record."""
    if connection is None:
        return "disconnected"
    if connection.method != PERSONAL_CONNECTION_METHOD:
        return "reconnect"
    return connection.status


def _connection_enabled(connection: Connection | None, method: str) -> bool:
    """Return whether a connection is active, enabled, and uses the expected method."""
    return bool(
        connection
        and connection.method == method
        and connection.status == "connected"
        and connection.enabled
    )


def _view(
    source: Upstream,
    instance: Connector | None = None,
    connection: Connection | None = None,
    *,
    active_count: int | None = None,
    catalog_controlled: bool = False,
) -> ConnectorView:
    """Build a user-facing connector view from catalog and connection state."""
    personal = source.is_personal
    status = _status(connection) if personal else "connected"
    return ConnectorView(
        id=source.id,
        label=source.label or source.id,
        globally_enabled=instance.enabled if instance else not (personal or catalog_controlled),
        enabled=_connection_enabled(
            connection, PERSONAL_CONNECTION_METHOD if personal else SHARED_CONNECTION_METHOD
        ),
        status=status,
        credential_mode=source.credential_mode,
        description=source.description,
        active_count=active_count,
        tags=source.tags,
        icon=source.icon,
        authentication_method=source.web_auth.method if source.web_auth is not None else None,
        private_connector=source.owner_id is not None,
    )


def _current(
    instance: Connector | None, connection: Connection | None, credential: ConnectorCredential
) -> bool:
    """Return whether stored state still matches a credential's bound revisions."""
    return bool(
        instance
        and instance.enabled
        and instance.updated_at == credential.global_revision
        and connection
        and connection.enabled
        and connection.revision == credential.revision
        and connection.id == credential.connection_id
        and _status(connection) == "connected"
    )


class ConnectorService(PublishedCatalog):
    """Manage connector discovery, credentials, enablement, and catalog access."""

    def __init__(
        self, database: Database, manifest: Manifest, *, persistent_catalog: bool = False
    ) -> None:
        """Initialize connector state from a manifest and its backing database."""
        super().__init__(database, manifest)
        self.database = database
        self._persistent_catalog = persistent_catalog
        self._managed_auth = ManagedAuthResolver(manifest.oauth_token_origins)
        self._sources = {source.id: source for source in manifest.upstreams}
        self._personal_ids = frozenset(
            source.id for source in manifest.upstreams if source.is_personal
        )

    async def _source(self, connector_id: str, user_id: UUID | None = None) -> Upstream:
        """Resolve a connector source visible to the optional user."""
        sources = (await self.current()).sources if self._persistent_catalog else self._sources
        source = sources.get(connector_id)
        if source is None or source.owner_id not in (None, user_id):
            raise ConnectorError("Connector not found.")
        return source

    async def _catalog_sources(self, user_id: UUID) -> dict[str, Upstream]:
        """Return catalog sources visible to a user."""
        if not self._persistent_catalog:
            return self._sources
        return {
            source.id: source
            for source in (await self.current()).sources.values()
            if source.owner_id in (None, user_id)
        }

    async def _personal_source(self, connector_id: str, user_id: UUID | None = None) -> Upstream:
        """Resolve a visible connector that requires personal credentials."""
        source = await self._source(connector_id, user_id)
        if not source.is_personal:
            raise ConnectorError("The catalog manages this connector.")
        return source

    @staticmethod
    async def _enabled(store: Store, connector_id: str) -> datetime:
        """Require global enablement and return the connector's current revision."""
        instance = await store.get_connector(connector_id)
        if not instance or not instance.enabled:
            raise ConnectorError("This connector is disabled.")
        return instance.updated_at

    @staticmethod
    async def _lock_current_definition(store: Store, source: Upstream) -> Connector:
        """Lock and return a persistent definition that still matches its source."""
        locked = await store.lock_catalog_definition(source.id)
        if (
            locked is None
            or locked[0].archived
            or locked[0].profile_identity != _profile_identity(source)
            or locked[0].namespace != source.namespace
            or locked[1].owner_id != source.owner_id
        ):
            raise ConnectorError("This connector changed. Reload and retry.")
        return locked[1]

    async def list_connectors(self, user_id: UUID) -> list[ConnectorView]:
        """List visible connectors with per-user state and active-user counts."""
        sources = await self._catalog_sources(user_id)
        personal_ids = frozenset(source.id for source in sources.values() if source.is_personal)
        shared_ids = sources.keys() - personal_ids
        async with self.database.transaction() as store:
            instances = {item.id: item for item in await store.list_connectors()}
            connections = {
                item.connector_id: item for item in await store.list_connections(user_id)
            }
            active_counts = await store.active_connection_counts(
                personal_ids, method=PERSONAL_CONNECTION_METHOD
            )
            active_counts.update(
                await store.active_connection_counts(shared_ids, method=SHARED_CONNECTION_METHOD)
            )
        return [
            _view(
                source,
                instances.get(source.id),
                connections.get(source.id),
                active_count=active_counts.get(source.id, 0),
                catalog_controlled=self._persistent_catalog,
            )
            for source in sources.values()
        ]

    @staticmethod
    async def _require_active_account(store: Store, user_id: UUID) -> None:
        """Reject connector operations for missing or suspended accounts."""
        principal = await store.get_principal(user_id)
        if principal is None or principal.suspended_at is not None:
            raise ConnectorError("This account is inactive.")

    async def _catalog_state(
        self, store: Store, source: Upstream, user_id: UUID
    ) -> tuple[ConnectorView, Connector | None, Connection | None]:
        """Load a connector view and records after validating user access."""
        if source.owner_id not in (None, user_id):
            raise ConnectorError("Connector not found.")
        await self._require_active_account(store, user_id)
        instance = await store.get_connector(source.id)
        connection = await store.get_connection(user_id, source.id)
        return (
            _view(source, instance, connection, catalog_controlled=self._persistent_catalog),
            instance,
            connection,
        )

    async def list_tools(self, user_id: UUID, connector_id: str) -> ConnectorCatalog:
        """Return the portal catalog for one visible connector."""
        return await self._inspect_catalog(user_id, await self._source(connector_id, user_id))

    async def test_catalog_connector(self, actor_id: UUID, connector_id: str) -> CatalogProbe:
        """Probe a catalog connector while guarding against definition changes."""
        async with self.database.transaction() as store:
            await store.lock_administrator(actor_id)
        snapshot = await self.current()
        source = snapshot.sources.get(connector_id)
        if source is None or source.owner_id is not None:
            raise CatalogNotFoundError("Connector not found.")
        if source.is_personal:
            return CatalogProbe("personal")
        try:
            tools = await self._list_connector_tools(source)
        except Exception:  # noqa: BLE001 - shield upstream diagnostics and system credentials
            return CatalogProbe("unavailable")
        async with self.database.transaction() as store:
            await store.lock_administrator(actor_id)
        if (await self.current()).revisions.get(connector_id) != snapshot.revisions[connector_id]:
            raise CatalogConflictError("This connector changed. Reload and retry.")
        return CatalogProbe("ready", tuple(tool.name for tool in tools))

    async def test_private_connector(self, user_id: UUID, connector_id: str) -> CatalogProbe:
        """Probe a user-owned connector while guarding credentials and revisions."""
        snapshot = await self.current()
        source = snapshot.sources.get(connector_id)
        if source is None or source.owner_id != user_id:
            raise CatalogNotFoundError("Connector not found.")
        async with self.database.transaction() as store:
            await self._require_active_account(store, user_id)
        if source.is_personal:
            try:
                credential = await self._credential_for_source(user_id, source)
            except ConnectorError:
                return CatalogProbe("personal")
        else:
            credential = None
        try:
            tools = await self._list_connector_tools(source, credential)
        except Exception:  # noqa: BLE001 - shield upstream diagnostics and personal credentials
            return CatalogProbe("unavailable")
        async with self.database.transaction() as store:
            await self._require_active_account(store, user_id)
        if (await self.current()).revisions.get(connector_id) != snapshot.revisions[
            connector_id
        ] or (
            credential is not None and not await self.is_current(user_id, connector_id, credential)
        ):
            raise CatalogConflictError("This connector changed. Reload and retry.")
        return CatalogProbe("ready", tuple(tool.name for tool in tools))

    async def _inspect_catalog(self, user_id: UUID, source: Upstream) -> ConnectorCatalog:
        """Inspect a connector and map internal failures to portal-safe status."""
        view = _view(source)
        credential = None
        try:
            async with self.database.transaction() as store:
                view, instance, connection = await self._catalog_state(store, source, user_id)
                if not (view.globally_enabled and view.enabled):
                    return ConnectorCatalog(view, "inactive")
                if source.is_personal and instance is not None:
                    credential = await self._read_credential(
                        store, user_id, source, instance.updated_at
                    )
                    if not _current(instance, connection, credential):
                        return ConnectorCatalog(view, "inactive")
            self._require_credential_binding(source, credential)
            if source.web_auth is None:
                remote = await self._fetch_upstream_tools(
                    source, credential.token if credential is not None else None
                )
            else:
                remote = await self._fetch_managed_tools(
                    source, credential.material if credential is not None else None
                )
            tools = discover_tools(source, remote.tools, secret=remote.secret)
            async with self.database.transaction() as store:
                view, _, _ = await self._catalog_state(store, source, user_id)
                current = (
                    view.globally_enabled
                    and view.enabled
                    and (
                        credential is None
                        or await self._active_credential(store, user_id, source, credential)
                    )
                )
            if not current or (
                self._persistent_catalog and source != await self._source(source.id, user_id)
            ):
                return ConnectorCatalog(view, "inactive")
            return ConnectorCatalog(view, "ready", tools)
        except ConnectorError:
            return ConnectorCatalog(view, "inactive")
        except Exception:  # noqa: BLE001 - shield storage credentials and upstream diagnostics
            return ConnectorCatalog(view, "unavailable")

    async def available(self, user_id: UUID) -> dict[str, ConnectorRevision]:
        """Return active connection revisions for all sources visible to the principal."""
        if self._persistent_catalog:
            snapshot = await self.current()
            sources = (
                source for source in snapshot.sources.values() if source.id in snapshot.enabled
            )
        else:
            sources = iter(self._sources.values())
        personal_ids: set[str] = set()
        shared_ids: set[str] = set()
        for source in sources:
            if source.owner_id in (None, user_id):
                (personal_ids if source.is_personal else shared_ids).add(source.id)
        if not (personal_ids or shared_ids):
            return {}
        revisions: dict[str, ConnectorRevision] = {}
        async with self.database.transaction() as store:
            if personal_ids:
                revisions.update(
                    await store.active_connection_revisions(
                        user_id, personal_ids, method=PERSONAL_CONNECTION_METHOD
                    )
                )
            if shared_ids:
                revisions.update(
                    await store.active_connection_revisions(
                        user_id, shared_ids, method=SHARED_CONNECTION_METHOD
                    )
                )
        return revisions

    @staticmethod
    async def _active_credential(
        store: Store, user_id: UUID, source: Upstream, credential: ConnectorCredential
    ) -> bool:
        """Return whether a credential still matches the active connection revision."""
        revisions = await store.active_connection_revisions(
            user_id,
            (source.id,),
            method=PERSONAL_CONNECTION_METHOD if source.is_personal else SHARED_CONNECTION_METHOD,
        )
        return revisions.get(source.id) == (
            credential.revision,
            credential.global_revision,
            credential.connection_id,
        )

    async def is_current(
        self, user_id: UUID, connector_id: str, credential: ConnectorCredential
    ) -> bool:
        """Return whether a credential remains valid for an available connector."""
        if self._persistent_catalog:
            snapshot = await self.current()
            source = snapshot.sources.get(connector_id)
            if (
                source is None
                or source.owner_id not in (None, user_id)
                or not source.is_user_scoped
                or connector_id not in snapshot.enabled
            ):
                return False
        else:
            if connector_id not in self._personal_ids:
                return False
            source = self._sources[connector_id]
        async with self.database.transaction() as store:
            return await self._active_credential(store, user_id, source, credential)

    async def _list_upstream_tools(
        self, source: Upstream, token: str | None
    ) -> tuple[ValidatedTool, ...]:
        """Validate the approved tools returned by an upstream probe."""
        remote = await self._fetch_upstream_tools(source, token)
        return validated_readonly_tools(source, remote.tools, secret=remote.secret)

    @staticmethod
    async def _fetch_upstream_tools(source: Upstream, token: str | None) -> _UpstreamTools:
        """Fetch MCP tool metadata with any configured outbound bearer."""
        source = resolve_upstream_token(source)
        secret = (
            source.auth.token.get_secret_value() if source.auth and source.auth.token else token
        )
        async with (
            asyncio.timeout(source.timeout_seconds),
            connect(source, token=token) as client,
        ):
            tools = await client.list_tools()
        return _UpstreamTools(tuple(tools), secret)

    async def prepare_managed(
        self, source: Upstream, material: dict[str, str] | None = None
    ) -> PreparedCredentials:
        """Prepare managed credentials from supplied or shared catalog material."""
        policy = source.web_auth
        if policy is None:
            raise ConnectorError("This connector has no managed authentication.")
        if material is None and policy.scope == "shared":
            async with self.database.transaction() as store:
                material = await store.read_catalog_credentials(
                    source.id, expected_identity=_profile_identity(source)
                )
        if material is None:
            raise ConnectorError("This connector's credentials are unavailable.")
        return await self._managed_auth.prepare(policy, material)

    @staticmethod
    def _require_credential_binding(
        source: Upstream, credential: ConnectorCredential | None
    ) -> None:
        """Require that observed credentials still belong to the connector definition."""
        if (
            credential is not None
            and credential.binding is not None
            and credential.binding != _profile_identity(source)
        ):
            raise ConnectorError("This connector changed. Reload and retry.")

    async def _list_connector_tools(
        self, source: Upstream, credential: ConnectorCredential | None = None
    ) -> tuple[ValidatedTool, ...]:
        """List approved tools through the connector's configured authentication path."""
        self._require_credential_binding(source, credential)
        if source.web_auth is None:
            return await self._list_upstream_tools(
                source, credential.token if credential is not None else None
            )
        return await self._list_managed_tools(
            source, credential.material if credential is not None else None
        )

    async def _list_managed_tools(
        self, source: Upstream, material: dict[str, str] | None
    ) -> tuple[ValidatedTool, ...]:
        """Validate the approved tools returned by a managed upstream probe."""
        remote = await self._fetch_managed_tools(source, material)
        return validated_readonly_tools(source, remote.tools, secret=remote.secret)

    async def _fetch_managed_tools(
        self, source: Upstream, material: dict[str, str] | None
    ) -> _UpstreamTools:
        """Fetch MCP tool metadata using prepared managed credentials."""
        async with asyncio.timeout(source.timeout_seconds):
            prepared = await self.prepare_managed(source, material)
            async with connect(source, prepared=prepared) as client:
                tools = await client.list_tools()
        return _UpstreamTools(tuple(tools), prepared.token)

    async def _probe(self, source: Upstream, token: str) -> bool:
        """Test a personal bearer token without exposing upstream diagnostics."""
        try:
            return bool(await self._list_upstream_tools(source, token))
        except Exception:  # noqa: BLE001 - discard untrusted SaaS diagnostics
            return False

    async def set_global_enabled(
        self,
        connector_id: str,
        enabled: bool,  # noqa: FBT001
        *,
        actor_id: UUID | None = None,
    ) -> None:
        """Set global connector availability and audit an administrative change."""
        if not self._persistent_catalog:
            await self._personal_source(connector_id)
        async with self.database.transaction() as store:
            if self._persistent_catalog:
                if actor_id is None:
                    raise ConnectorError("An administrator is required.")
                await store.lock_administrator(actor_id)
                locked = await store.lock_catalog_definition(connector_id)
                if locked is None or locked[0].archived or locked[1].owner_id is not None:
                    raise ConnectorError("Connector not found.")
                locked[0].revision += 1
            await store.upsert_connector(connector_id, enabled=enabled)
            if actor_id is not None:
                action = "admin.connector.enable" if enabled else "admin.connector.disable"
                await store.audit(actor_id, action, connector_id=connector_id)

    async def set_token(self, user_id: UUID, connector_id: str, token: str) -> None:
        """Validate, verify, and persist a user's personal bearer token."""
        source = await self._personal_source(connector_id, user_id)
        if source.web_auth is not None:
            raise ConnectorError("Use the credential setup for this connector.")
        if (
            not 1 <= len(token) <= MAX_PERSONAL_TOKEN_LENGTH
            or not token.isascii()
            or not token.isprintable()
            or " " in token
        ):
            raise ConnectorError("Enter a valid personal token.")
        await self._save_personal_access(user_id, source, {"access_token": token})

    async def set_credentials(
        self, user_id: UUID, connector_id: str, credentials: CredentialInput
    ) -> None:
        """Validate, verify, and persist a user's structured credentials."""
        source = await self._personal_source(connector_id, user_id)
        policy = source.web_auth
        if policy is None:
            raise ConnectorError("Use the token setup for this connector.")
        try:
            payload = credential_payload(policy, credentials)
        except CredentialInputError as error:
            raise ConnectorError(str(error)) from None
        await self._save_personal_access(user_id, source, payload)

    async def _save_personal_access(
        self, user_id: UUID, source: Upstream, payload: dict[str, str]
    ) -> None:
        """Verify personal access and persist it with optimistic revision checks."""
        connector_id = source.id
        async with self.database.transaction() as store:
            global_revision = await self._enabled(store, connector_id)
            previous = await store.get_connection(user_id, connector_id)
        if source.web_auth is None:
            if not await self._probe(source, payload["access_token"]):
                raise ConnectorError("Could not verify the token and approved tools.")
        else:
            try:
                tools = await self._list_managed_tools(source, payload)
            except Exception:  # noqa: BLE001 - shield credentials and upstream diagnostics
                tools = ()
            if not tools:
                raise ConnectorError("Could not verify the credentials and approved tools.")
            payload = {**payload, "authentication_method": source.web_auth.method}
        try:
            async with self.database.transaction() as store:
                if self._persistent_catalog:
                    await self._lock_current_definition(store, source)
                if await self._enabled(store, connector_id) != global_revision:
                    raise ConnectorError("This connector changed. Reload and retry.")
                await store.save_credential(
                    user_id,
                    connector_id,
                    method=PERSONAL_CONNECTION_METHOD,
                    secrets=payload,
                    expected_revision=previous.revision if previous else None,
                    expected_id=previous.id if previous else None,
                )
                await store.audit(user_id, "connector_connected", connector_id=connector_id)
        except RevisionConflictError:
            raise ConnectorError("This connection changed. Try again.") from None

    async def set_enabled(self, user_id: UUID, connector_id: str, enabled: bool) -> None:  # noqa: FBT001
        """Pause or resume a user's connector after validating current state."""
        source = await self._source(connector_id, user_id)
        async with self.database.transaction() as store:
            if self._persistent_catalog:
                await self._lock_current_definition(store, source)
            elif enabled and not source.is_personal:
                await store.ensure_connector(connector_id)
            await self._require_active_account(store, user_id)
            if enabled:
                await self._enabled(store, connector_id)
            if source.is_personal:
                if not await store.set_connection_enabled(
                    user_id, connector_id, enabled, method=PERSONAL_CONNECTION_METHOD
                ):
                    raise ConnectorError("Verify the service connection before changing its state.")
            else:
                await store.set_shared_connection_enabled(user_id, connector_id, enabled=enabled)
            event = "connector_resumed" if enabled else "connector_paused"
            await store.audit(user_id, event, connector_id=connector_id)

    async def delete(self, user_id: UUID, connector_id: str) -> None:
        """Delete a personal connection and its credentials."""
        source = await self._personal_source(connector_id, user_id)
        async with self.database.transaction() as store:
            if self._persistent_catalog:
                await self._lock_current_definition(store, source)
            await store.get_connection(user_id, connector_id, for_update=True)
            await store.delete_connection(user_id, connector_id)
            await store.audit(user_id, "connector_disconnected", connector_id=connector_id)

    async def test(self, user_id: UUID, connector_id: str) -> bool:
        """Test a user's saved personal credentials against the upstream service."""
        source = await self._personal_source(connector_id, user_id)
        credential = await self._credential_for_source(user_id, source)
        if source.web_auth is None:
            return credential.token is not None and await self._probe(source, credential.token)
        try:
            return bool(await self._list_connector_tools(source, credential))
        except Exception:  # noqa: BLE001 - shield credentials and upstream diagnostics
            return False

    async def credential(self, user_id: UUID, connector_id: str) -> ConnectorCredential:
        """Load the active credential bound to a visible user-scoped connector."""
        source = await self._source(connector_id, user_id)
        return await self._credential_for_source(user_id, source)

    async def _credential_for_source(self, user_id: UUID, source: Upstream) -> ConnectorCredential:
        """Load active revision data and secret material for a connector source."""
        if not source.is_user_scoped:
            raise ConnectorError("The catalog manages this connector.")
        async with self.database.transaction() as store:
            if not source.is_personal:
                revisions = await store.active_connection_revisions(
                    user_id, (source.id,), method=SHARED_CONNECTION_METHOD
                )
                revision = revisions.get(source.id)
                if revision is None:
                    raise ConnectorError("This connection is inactive.")
                return ConnectorCredential(None, *revision)
            global_revision = await self._enabled(store, source.id)
            return await self._read_credential(store, user_id, source, global_revision)

    async def _read_credential(
        self, store: Store, user_id: UUID, source: Upstream, global_revision: datetime
    ) -> ConnectorCredential:
        """Read and validate personal secret material from an active connection."""
        binding = _profile_identity(source) if self._persistent_catalog else None
        credential = await store.read_credential(
            user_id,
            source.id,
            method=PERSONAL_CONNECTION_METHOD,
            expected_identity=binding,
        )
        if credential is None or _status(credential.connection) != "connected":
            raise ConnectorError("Save a new token for this connector.")
        if not credential.connection.enabled:
            raise ConnectorError("This connection is inactive.")
        if source.web_auth is not None:
            if credential.secrets.get("authentication_method") != source.web_auth.method:
                raise ConnectorError("Save new credentials for this connector.")
            material = {
                key: value
                for key, value in credential.secrets.items()
                if key != "authentication_method" and isinstance(value, str)
            }
            return ConnectorCredential(
                None,
                credential.connection.revision,
                global_revision,
                credential.connection.id,
                material=material,
                binding=binding,
            )
        token = credential.secrets.get("access_token")
        if not isinstance(token, str) or not token:
            raise ConnectorError("Service access is unavailable.")
        return ConnectorCredential(
            token,
            credential.connection.revision,
            global_revision,
            credential.connection.id,
            binding=binding,
        )
