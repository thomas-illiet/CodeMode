"""Publish authorized upstream tools through a refreshable FastMCP provider."""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Any, Protocol

from fastmcp.exceptions import ToolError
from fastmcp.server.providers import Provider

from code_mode_gateway.catalog.published import _profile_identity
from code_mode_gateway.catalog.selection import validated_readonly_tools
from code_mode_gateway.upstreams.client import connect, resolve_upstream_token
from code_mode_gateway.usage.events import UsageOutcome
from code_mode_gateway.usage.gateway import UNAVAILABLE_TOOL_MESSAGE, InvocationUsage
from code_mode_gateway.usage.redis_buffer import UsageUnavailable

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
    from uuid import UUID

    from fastmcp import Client
    from fastmcp.tools import Tool
    from mcp_types import CallToolResult

    from code_mode_gateway.catalog.access import (
        ConnectorRevision,
        PersonalConnectors,
        RequestAuthority,
        RequestPrincipal,
        ToolKey,
    )
    from code_mode_gateway.catalog.config import Manifest, Upstream
    from code_mode_gateway.catalog.published import CatalogSnapshot
    from code_mode_gateway.observability.metrics import Metrics
    from code_mode_gateway.upstreams.personal import ConnectorCredential
    from code_mode_gateway.usage.gateway import UsageBuffer

logger = logging.getLogger(__name__)

_PERSONAL_CACHE_SIZE = 1024
_CONCURRENT_INSPECTIONS = 8


@dataclass(frozen=True)
class UpstreamCatalog:
    """Record validated tools and refresh status for one upstream."""

    tools: tuple[Tool, ...] = ()
    status: str = "unavailable"


@dataclass(frozen=True)
class CachedPersonalCatalog:
    """Cache a user-scoped catalog for one observed connector revision."""

    revision: ConnectorRevision
    valid_until: float
    catalog: UpstreamCatalog


def _credential_revision(credential: ConnectorCredential) -> ConnectorRevision:
    """Return the revision tuple that identifies connector credentials."""
    return credential.revision, credential.global_revision, credential.connection_id


def _visible_stamp(
    snapshot: CatalogSnapshot, user_id: UUID | None = None
) -> tuple[tuple[str, int, bool], ...]:
    """Return the catalog stamp visible globally or to one owner."""
    return tuple(
        entry for entry in snapshot.stamp if snapshot.sources[entry[0]].owner_id in (None, user_id)
    )


class PersonalClientFactory(Protocol):
    """Build an authenticated MCP client for a personal upstream."""

    def __call__(self, source: Upstream, /, *, token: str) -> Client:
        """Return a client bound to a user's personal token."""
        ...


@dataclass(frozen=True)
class ManagedCatalogAccess:
    """Bundle identity, connector, and client services for managed catalogs."""

    authority: RequestAuthority
    connectors: PersonalConnectors
    client_factory: PersonalClientFactory = connect


class CatalogProvider(Provider):
    """Expose only current, authorized, and validated upstream tools."""

    def __init__(  # noqa: PLR0913 - static and managed adapters use the same provider
        self,
        manifest: Manifest,
        metrics: Metrics,
        *,
        client_factory: Callable[[Upstream], Client] = connect,
        refresh_seconds: float = 30,
        managed: ManagedCatalogAccess | None = None,
        load_catalog: Callable[[], Awaitable[CatalogSnapshot]] | None = None,
        usage: UsageBuffer | None = None,
    ) -> None:
        """Configure catalog sources, refresh policy, identity, and usage services."""
        super().__init__()
        if usage is not None and managed is None:
            raise ValueError("MCP usage recording requires managed identities.")
        self._client = client_factory
        self._metrics = metrics
        self._refresh_seconds = refresh_seconds
        self._managed = managed
        self._load_catalog = load_catalog
        self._usage = usage
        self._catalog: CatalogSnapshot | None = None
        self._catalog_lock = asyncio.Lock()
        self._technical_sources = tuple(
            source for source in manifest.upstreams if not source.is_user_scoped
        )
        self._personal_sources = {
            source.id: source for source in manifest.upstreams if source.is_user_scoped
        }
        if self._personal_sources and managed is None:
            raise ValueError("Personal upstreams require managed authentication.")

        self._tools: dict[ToolKey, Tool] = {}
        self._personal_catalogs: OrderedDict[
            tuple[UUID, str, int | None], CachedPersonalCatalog
        ] = OrderedDict()
        self._inspection_slots = asyncio.Semaphore(_CONCURRENT_INSPECTIONS)
        self.ready = False

    async def _list_tools(self) -> Sequence[Tool]:
        """Return allowlisted tools from connectors active for the request principal."""
        if not await self.ensure_catalog_current():
            return ()
        initial = self._catalog
        managed = self._managed
        if managed is None:
            return tuple(self._tools.values())

        principal = managed.authority.principal()
        try:
            if principal is None or not await managed.authority.is_current(principal):
                return ()
            active = await managed.connectors.available(principal.user_id)
            personal_sources = {
                source_id
                for source_id in active
                if (source := self._personal_sources.get(source_id)) is not None
                and source.owner_id in (None, principal.user_id)
            }
            personal = {}
            if personal_sources:
                personal, active = await self._list_personal_tools(
                    managed,
                    principal,
                    {source_id: active[source_id] for source_id in personal_sources},
                )
            else:
                active = await managed.connectors.available(principal.user_id)
            current = await self._load_catalog() if self._load_catalog is not None else None
            if (
                initial is not None
                and (
                    current is None
                    or _visible_stamp(initial, principal.user_id)
                    != _visible_stamp(current, principal.user_id)
                )
            ) or not await managed.authority.is_current(principal):
                return ()
        except Exception:  # noqa: BLE001 - fail closed without current connector authorization
            return ()

        return (
            *(tool for (source_id, _), tool in self._tools.items() if source_id in active),
            *(tool for (source_id, _), tool in personal.items() if source_id in active),
        )

    async def _list_personal_tools(
        self,
        managed: ManagedCatalogAccess,
        principal: RequestPrincipal,
        eligible: dict[str, ConnectorRevision],
    ) -> tuple[dict[ToolKey, Tool], dict[str, ConnectorRevision]]:
        """Return allowlisted tools from eligible active personal connectors."""
        try:
            if not eligible:
                return {}, await managed.connectors.available(principal.user_id)
            catalogs = await asyncio.gather(
                *(
                    self._personal_catalog(principal, self._personal_sources[source_id], revision)
                    for source_id, revision in eligible.items()
                )
            )
            current = await managed.connectors.available(principal.user_id)
        except Exception:  # noqa: BLE001 - do not expose personal tools without proof of access
            return {}, {}

        return (
            {
                (source_id, tool.name): tool
                for (source_id, revision), catalog in zip(eligible.items(), catalogs, strict=True)
                if current.get(source_id) == revision
                for tool in catalog.tools
            },
            current,
        )

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[None]:
        """Refresh on startup, monitor changes, and clear state on shutdown."""
        await self.refresh()
        monitor = asyncio.create_task(self._monitor())
        try:
            yield
        finally:
            self.ready = False
            self._tools = {}
            self._personal_catalogs.clear()
            monitor.cancel()
            with suppress(asyncio.CancelledError):
                await monitor

    async def _monitor(self) -> None:
        """Refresh the catalog periodically until the provider stops."""
        while True:
            await asyncio.sleep(self._refresh_seconds)
            await self.refresh()

    async def refresh(self) -> None:
        """Force a complete catalog refresh."""
        await self._refresh_catalog(force=True)

    async def ensure_catalog_current(self) -> bool:
        """Refresh changed catalog definitions and report availability."""
        return await self._refresh_catalog(force=False)

    async def _refresh_catalog(self, *, force: bool) -> bool:
        """Synchronize provider state with static or persistent catalog sources."""
        if self._load_catalog is None:
            if force:
                await self._refresh_technical()
            return True
        try:
            snapshot = await self._load_catalog()
            if not force and self._catalog is not None and self._catalog.stamp == snapshot.stamp:
                return True
            async with self._catalog_lock:
                snapshot = await self._load_catalog()
                previous = self._catalog
                if previous is None or previous.stamp != snapshot.stamp:
                    refresh_public = previous is None or _visible_stamp(previous) != _visible_stamp(
                        snapshot
                    )
                    self._personal_sources = {
                        source.id: source
                        for source in snapshot.sources.values()
                        if source.is_user_scoped and source.id in snapshot.enabled
                    }
                    if refresh_public:
                        self._personal_catalogs.clear()
                        self._tools.clear()
                        self._technical_sources = tuple(
                            source
                            for source in snapshot.sources.values()
                            if not source.is_user_scoped and source.id in snapshot.enabled
                        )
                    if refresh_public or force:
                        await self._refresh_technical(snapshot)
                    self._catalog = snapshot
                elif force:
                    await self._refresh_technical(snapshot)
        except Exception:  # noqa: BLE001 - never continue using stale catalog authorization
            self.ready = False
            self._catalog = None
            self._tools.clear()
            return False
        return True

    async def _refresh_technical(self, snapshot: CatalogSnapshot | None = None) -> None:
        """Inspect global upstreams and update readiness and refresh metrics."""
        sources = self._technical_sources
        results = await asyncio.gather(
            *(
                self._inspect(source, definition_revision=snapshot.active_revision(source.id))
                if snapshot is not None
                else self._inspect(source)
                for source in sources
            )
        )
        self._tools = {
            (source.id, tool.name): tool
            for source, result in zip(sources, results, strict=True)
            for tool in result.tools
        }
        configured = self._tools or self._personal_sources or self._load_catalog is not None
        self.ready = bool(configured) and all(
            not source.required or result.status == "ok"
            for source, result in zip(sources, results, strict=True)
        )
        self._metrics.catalog_tools.set(len(self._tools))
        self._metrics.catalog_ready.set(int(self.ready))
        for source, result in zip(sources, results, strict=True):
            self._metrics.upstream_refresh.labels(source.id, result.status).inc()
            if result.status != "ok":
                logger.warning("catalog_refresh_%s upstream=%s", result.status, source.id)

    def _cached_personal(
        self, key: tuple[UUID, str, int | None], revision: ConnectorRevision
    ) -> UpstreamCatalog | None:
        """Return a fresh matching personal catalog and update its LRU position."""
        entry = self._personal_catalogs.get(key)
        if entry is not None and entry.revision == revision and monotonic() < entry.valid_until:
            self._personal_catalogs.move_to_end(key)
            return entry.catalog
        return None

    async def _personal_catalog(
        self, principal: RequestPrincipal, source: Upstream, revision: ConnectorRevision
    ) -> UpstreamCatalog:
        """Return or refresh a concurrency-limited user-scoped catalog."""
        key = (principal.user_id, source.id, self._active_definition(source.id))
        cached = self._cached_personal(key, revision)
        if cached is not None:
            return cached
        async with self._inspection_slots:
            cached = self._cached_personal(key, revision)
            if cached is not None:
                return cached
            return await self._refresh_personal(principal, source, revision, key)

    async def _refresh_personal(
        self,
        principal: RequestPrincipal,
        source: Upstream,
        revision: ConnectorRevision,
        key: tuple[UUID, str, int | None],
    ) -> UpstreamCatalog:
        """Inspect and cache a personal connector after repeated authorization checks."""
        managed = self._managed
        if managed is None or source.owner_id not in (None, principal.user_id):
            return UpstreamCatalog()
        user_id = principal.user_id
        try:
            if not await managed.authority.is_current(principal):
                return UpstreamCatalog()
            credential = await managed.connectors.credential(user_id, source.id)
            if _credential_revision(
                credential
            ) != revision or not await managed.connectors.is_current(
                user_id, source.id, credential
            ):
                return UpstreamCatalog()
            catalog = await self._inspect(source, credential=credential, definition_revision=key[2])
            if not await managed.connectors.is_current(
                user_id, source.id, credential
            ) or not await self._definition_is_current(source.id, key[2]):
                return UpstreamCatalog()
        except Exception:  # noqa: BLE001 - no credentials or upstream details enter logs
            return UpstreamCatalog()
        self._personal_catalogs[key] = CachedPersonalCatalog(
            revision,
            monotonic() + self._refresh_seconds,
            catalog,
        )
        self._personal_catalogs.move_to_end(key)
        if len(self._personal_catalogs) > _PERSONAL_CACHE_SIZE:
            self._personal_catalogs.popitem(last=False)
        return catalog

    async def _open_client(
        self, source: Upstream, credential: ConnectorCredential | None = None
    ) -> tuple[Client, str | None]:
        """Open the correctly authenticated client and return its opaque secret."""
        if (
            credential is not None
            and credential.binding is not None
            and credential.binding != _profile_identity(source)
        ):
            raise ToolError("This connector authorization has changed. Retry the request.")
        if source.web_auth is not None:
            if self._managed is None:
                raise ToolError("This connector is unavailable.")
            prepared = await self._managed.connectors.prepare_managed(
                source, credential.material if credential is not None else None
            )
            return connect(source, prepared=prepared), prepared.token
        if not source.is_personal:
            auth = source.auth
            secret = auth.token.get_secret_value() if auth is not None and auth.token else None
            return self._client(source), secret
        token = credential.token if credential is not None else None
        if token is None or self._managed is None:
            raise ToolError("This connector is unavailable.")
        return self._managed.client_factory(source, token=token), token

    async def _inspect(
        self,
        source: Upstream,
        *,
        credential: ConnectorCredential | None = None,
        definition_revision: int | None = None,
    ) -> UpstreamCatalog:
        """Inspect an upstream and bind every valid allowlisted read-only tool."""
        revision = _credential_revision(credential) if credential is not None else None
        try:
            resolved_source = resolve_upstream_token(source)
            async with asyncio.timeout(source.timeout_seconds):
                client, secret = await self._open_client(resolved_source, credential)
                if source.web_auth is not None and not await self._definition_is_current(
                    source.id, definition_revision
                ):
                    return UpstreamCatalog()
                async with client:
                    remote = await client.list_tools()
        except Exception:  # noqa: BLE001 - untrusted MCP and transport failures
            return UpstreamCatalog()

        approved: list[Tool] = []
        approved_names: set[str] = set()
        for selected in validated_readonly_tools(source, remote, secret=secret):
            exposed = selected.gateway_tool
            exposed.bind(
                self._invoker(
                    source, selected.tool.name, selected.name, revision, definition_revision
                ),
                input_validator=selected.input_validator,
                output_validator=selected.output_validator,
            )
            approved.append(exposed)
            approved_names.add(selected.tool.name)
        complete = all(
            approved_names.issuperset(entry.exact_names)
            if entry.exact_names
            else any(entry.matches(name) for name in approved_names)
            for entry in source.allowed_tools
        )
        status = "ok" if complete else "drift"
        return UpstreamCatalog(tuple(approved), status)

    def _active_definition(self, connector_id: str) -> int | None:
        """Return the active persistent definition revision for a connector."""
        return self._catalog.active_revision(connector_id) if self._catalog is not None else None

    async def _definition_is_current(self, connector_id: str, revision: int | None) -> bool:
        """Return whether a persistent connector definition still has its revision."""
        if self._load_catalog is None:
            return True
        return (
            revision is not None
            and (await self._load_catalog()).active_revision(connector_id) == revision
        )

    async def _authorize_call(
        self,
        source: Upstream,
        public_name: str,
        resolved_revision: ConnectorRevision | None,
        definition_revision: int | None = None,
    ) -> ConnectorCredential | None:
        """Authorize a tool call and return any required user credential."""
        managed = self._managed
        principal = managed.authority.principal() if managed is not None else None
        if source.owner_id is not None and (
            principal is None or source.owner_id != principal.user_id
        ):
            raise ToolError("This connector is unavailable.")
        if not await self._definition_is_current(source.id, definition_revision):
            raise ToolError("This connector definition has changed. Retry the request.")
        if managed is not None:
            if principal is None or not await managed.authority.is_current(principal):
                raise ToolError("This MCP identity is no longer authorized.")
            if source.id not in await managed.connectors.available(principal.user_id):
                raise ToolError("This connector is unavailable.")
        if not source.is_user_scoped:
            if (source.id, public_name) not in self._tools:
                raise ToolError("This tool is no longer approved in the active catalog.")
            return None

        if managed is None or principal is None:
            raise ToolError("This connector is unavailable.")
        return await self._authorize_personal_call(
            managed, principal, source, public_name, resolved_revision
        )

    async def _authorize_personal_call(
        self,
        managed: ManagedCatalogAccess,
        principal: RequestPrincipal,
        source: Upstream,
        public_name: str,
        resolved_revision: ConnectorRevision | None,
    ) -> ConnectorCredential:
        """Revalidate a personal tool and return its current credential material."""
        connectors = managed.connectors
        available = await connectors.available(principal.user_id)
        revision = available.get(source.id)
        if revision is None:
            raise ToolError("This connector is unavailable.")
        if revision != resolved_revision:
            raise ToolError("This connector authorization has changed. Retry the request.")
        catalog = await self._personal_catalog(principal, source, revision)
        if not any(tool.name == public_name for tool in catalog.tools):
            raise ToolError("This tool is no longer approved in the active catalog.")

        credential = await connectors.credential(principal.user_id, source.id)
        if (
            _credential_revision(credential) != revision
            or not await connectors.is_current(principal.user_id, source.id, credential)
            or not await managed.authority.is_current(principal)
        ):
            raise ToolError("This connector authorization has changed. Retry the request.")
        return credential

    async def _invocation_is_current(
        self, source: Upstream, public_name: str, credential: ConnectorCredential | None
    ) -> bool:
        """Return whether identity, connector access, and tool admission remain current."""
        managed = self._managed
        if managed is None:
            return True
        principal = managed.authority.principal()
        if (
            principal is None
            or source.owner_id not in (None, principal.user_id)
            or not await managed.authority.is_current(principal)
        ):
            return False
        revision = (await managed.connectors.available(principal.user_id)).get(source.id)
        if revision is None:
            return False
        if credential is not None:
            return _credential_revision(
                credential
            ) == revision and await managed.connectors.is_current(
                principal.user_id, source.id, credential
            )
        return (source.id, public_name) in self._tools

    def _invoker(
        self,
        source: Upstream,
        original_name: str,
        public_name: str,
        resolved_revision: ConnectorRevision | None,
        definition_revision: int | None = None,
    ) -> Callable[[dict[str, Any]], Awaitable[CallToolResult]]:
        """Build the bound invocation function for one exposed upstream tool."""
        upstream = "[private]" if source.owner_id is not None else source.id

        async def invoke(arguments: dict[str, Any]) -> CallToolResult:
            """Authorize and dispatch one invocation while recording failures."""
            calls = self._metrics.upstream_calls
            try:
                credential = await self._authorize_call(
                    source, public_name, resolved_revision, definition_revision
                )
            except ToolError:
                calls.labels(upstream, "error").inc()
                raise
            except Exception:  # noqa: BLE001 - shield storage and credential errors
                calls.labels(upstream, "error").inc()
                raise ToolError("This connector authorization is unavailable.") from None
            return await self._invoke_upstream(
                source,
                original_name,
                public_name,
                arguments,
                credential,
                definition_revision=definition_revision,
                upstream=upstream,
            )

        return invoke

    async def _invoke_upstream(  # noqa: PLR0913 - current authorization and metrics label
        self,
        source: Upstream,
        original_name: str,
        public_name: str,
        arguments: dict[str, Any],
        credential: ConnectorCredential | None,
        *,
        definition_revision: int | None,
        upstream: str,
    ) -> CallToolResult:
        """Dispatch a timed upstream call and finalize usage and outcome metrics."""
        usage = InvocationUsage(self._usage, self._metrics) if self._usage is not None else None
        outcome = UsageOutcome.ERROR
        try:
            with self._metrics.upstream_latency.labels(upstream).time():
                async with asyncio.timeout(source.timeout_seconds) as upstream_timeout:
                    result = await self._call_upstream(
                        source,
                        original_name,
                        public_name,
                        arguments,
                        credential,
                        definition_revision=definition_revision,
                        usage=usage,
                        upstream_timeout=upstream_timeout,
                    )
            if result is not None and not result.is_error:
                outcome = UsageOutcome.OK
        except UsageUnavailable:
            raise ToolError(UNAVAILABLE_TOOL_MESSAGE) from None
        except TimeoutError:
            outcome = UsageOutcome.TIMEOUT
            raise ToolError("The upstream timed out. Try again with a narrower request.") from None
        except asyncio.CancelledError:
            outcome = UsageOutcome.CANCELLED
            raise
        except Exception:  # noqa: BLE001 - never relay upstream exception bodies
            raise ToolError("The upstream tool is unavailable or returned an error.") from None
        finally:
            if outcome != UsageOutcome.CANCELLED:
                self._metrics.upstream_calls.labels(upstream, outcome.value).inc()
            if usage is not None:
                await usage.finish(outcome)
        if result is None:
            raise ToolError("This connector authorization has changed. Retry the request.")
        return result

    async def _call_upstream(  # noqa: PLR0913 - include current identity and catalog revision
        self,
        source: Upstream,
        original_name: str,
        public_name: str,
        arguments: dict[str, Any],
        credential: ConnectorCredential | None,
        *,
        definition_revision: int | None,
        usage: InvocationUsage | None,
        upstream_timeout: asyncio.Timeout,
    ) -> CallToolResult | None:
        """Open, admit, revalidate, and execute one upstream MCP call."""
        client, _ = await self._open_client(source, credential)
        if (source.web_auth is not None or source.owner_id is not None) and not (
            await self._dispatch_is_current(source, public_name, credential, definition_revision)
        ):
            return None
        async with client:
            if usage is not None:
                managed = self._managed
                principal = managed.authority.principal() if managed is not None else None
                if principal is None:
                    return None
                await usage.admit(principal.user_id, upstream_timeout)
            # Both the connection handshake and Redis admission await network I/O.
            if not await self._dispatch_is_current(
                source, public_name, credential, definition_revision
            ):
                return None
            if usage is None:
                return await client.call_tool_mcp(original_name, arguments)
            return await usage.dispatch(client, original_name, arguments)

    async def _dispatch_is_current(
        self,
        source: Upstream,
        public_name: str,
        credential: ConnectorCredential | None,
        definition_revision: int | None,
    ) -> bool:
        """Return whether authorization and definition state remain dispatchable."""
        return await self._invocation_is_current(
            source, public_name, credential
        ) and await self._definition_is_current(source.id, definition_revision)
