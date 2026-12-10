import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_request
from httpx2 import ASGITransport, AsyncClient
from mcp_types import (
    CLIENT_CAPABILITIES_META_KEY,
    PROTOCOL_VERSION_META_KEY,
    CallToolResult,
    ToolAnnotations,
)
from pydantic import ValidationError
from starlette.datastructures import Headers

from code_mode_gateway.catalog import provider
from code_mode_gateway.catalog.access import BearerPrincipal
from code_mode_gateway.catalog.config import Manifest
from code_mode_gateway.catalog.provider import CatalogProvider, ManagedCatalogAccess
from code_mode_gateway.catalog.published import CatalogSnapshot
from code_mode_gateway.observability.metrics import Metrics
from code_mode_gateway.persistence import MCP_TOOL_SCOPE
from code_mode_gateway.transport.auth import GatewayAuthority
from code_mode_gateway.transport.server import build_app
from code_mode_gateway.transport.settings import ManagedSettings, Settings
from code_mode_gateway.upstreams import client as upstream_client
from code_mode_gateway.upstreams.personal import ConnectorCredential
from code_mode_gateway.usage.events import UsageOutcome
from code_mode_gateway.usage.redis_buffer import UsageUnavailable


class FixtureDatabase:
    def __init__(self):
        self.users = {name: uuid4() for name in ("alice", "bob")}
        self.tokens = {name: uuid4() for name in self.users}
        self.revoked = set()
        self.suspended = set()
        self.scopes = dict.fromkeys(self.users, MCP_TOOL_SCOPE)
        self.unavailable = False

    @asynccontextmanager
    async def transaction(self):
        await self.check()
        yield self

    async def check(self):
        if self.unavailable:
            raise RuntimeError("private database diagnostic")

    async def close(self):
        pass

    async def verify_mcp_token(self, bearer):
        name = bearer.removeprefix("fixture-")
        if not bearer.startswith("fixture-") or name not in self.users or name in self.revoked:
            return None
        return SimpleNamespace(
            id=self.tokens[name],
            principal_id=self.users[name],
            expires_at=datetime.now(UTC) + timedelta(days=1),
            scope=self.scopes[name],
        )

    async def verify_mcp_token_id(self, principal_id, token_id):
        return any(
            self.users[name] == principal_id and stored == token_id and name not in self.revoked
            for name, stored in self.tokens.items()
        )

    async def find_trusted_principal(self, source, subject):
        if source == "fixture-proxy" and subject in self.users:
            suspended_at = datetime.now(UTC) if subject in self.suspended else None
            return SimpleNamespace(id=self.users[subject], suspended_at=suspended_at)
        return None


class FixtureConnectors:
    def __init__(self, database, remote_tool):
        revision = datetime.now(UTC)
        self.database = database
        self.credentials = {
            user_id: ConnectorCredential(f"outbound-{name}", 1, revision, uuid4())
            for name, user_id in database.users.items()
        }
        self.active = {user_id: {"fixtures"} for user_id in database.users.values()}
        self.shared_revisions = {
            user_id: (1, revision, uuid4()) for user_id in database.users.values()
        }
        self.remote_tool = remote_tool
        self.drifted = set()
        self.unreachable = set()
        self.broken_credentials = set()
        self.stale_revisions = set()
        self.disabled_during_discovery = set()
        self.lookup_unavailable = False
        self.calls = []
        self.catalog_reads = []
        self.revoke_after_first = False
        self.pause_after_first = False

    async def available(self, user_id):
        if self.lookup_unavailable:
            raise RuntimeError("private connector lookup error")
        available = {}
        for source_id in self.active.get(user_id, ()):
            if source_id == "fixtures":
                credential = self.credentials.get(user_id)
                if credential is None:
                    continue
                available[source_id] = (
                    credential.revision,
                    credential.global_revision,
                    credential.connection_id,
                )
            else:
                available[source_id] = self.shared_revisions[user_id]
        return available

    async def credential(self, user_id, _upstream_id):
        if user_id in self.broken_credentials:
            raise RuntimeError("private credential error")
        return self.credentials[user_id]

    async def is_current(self, user_id, _upstream_id, credential):
        return user_id not in self.stale_revisions and self.credentials.get(user_id) == credential

    def connect(self, _source, *, token):
        return FixtureRemote(self, token)


class FixtureRemote:
    def __init__(self, connectors, token):
        self.connectors = connectors
        self.token = token

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return None

    async def list_tools(self):
        name = self.token.removeprefix("outbound-")
        self.connectors.catalog_reads.append(name)
        if name in self.connectors.unreachable:
            raise RuntimeError("private upstream error")
        tool = self.connectors.remote_tool
        if name in self.connectors.drifted:
            tool = tool.model_copy(update={"annotations": ToolAnnotations(read_only_hint=False)})
        if name in self.connectors.disabled_during_discovery:
            self.connectors.credentials.pop(self.connectors.database.users[name], None)
        return [tool]

    async def call_tool_mcp(self, tool, arguments):
        name = self.token.removeprefix("outbound-")
        self.connectors.calls.append((name, tool, arguments))
        if self.connectors.revoke_after_first:
            self.connectors.database.revoked.add(name)
        if self.connectors.pause_after_first:
            user_id = self.connectors.database.users[name]
            self.connectors.active[user_id].discard("fixtures")
        await asyncio.sleep(0)
        return CallToolResult(content=[], structured_content={"owner": name})


@pytest.fixture
async def managed_gateway():
    inventory = FastMCP("fixture")

    @inventory.tool(annotations=ToolAnnotations(read_only_hint=True))
    def read_inventory(project: str) -> dict[str, str]:
        """Read the inventory records."""
        outbound_key = get_http_request().headers.get("x-api-key", "anonymous")
        return {"owner": outbound_key.removeprefix("outbound-"), "project": project}

    @inventory.tool(annotations=ToolAnnotations(read_only_hint=True))
    def unlisted_inventory(project: str) -> dict[str, str]:
        """Read a tool omitted from the gateway allowlist."""
        return {"project": project}

    async with Client(inventory) as client:
        remote_tool = next(
            tool for tool in await client.list_tools() if tool.name == "read_inventory"
        )

    manifest = Manifest.model_validate(
        {
            "version": 1,
            "upstreams": [
                {
                    "id": "fixtures",
                    "url": "https://fixtures.invalid/mcp",
                    "namespace": "fixtures",
                    "auth": {"header": "X-API-Key", "value": "{token}"},
                    "allowed_tools": [{"name": remote_tool.name}],
                }
            ],
        }
    )
    database = FixtureDatabase()
    connectors = FixtureConnectors(database, remote_tool)

    def build(
        profile="code",
        *,
        trusted_source=None,
        connector_client=None,
        usage=None,
        catalog_config=None,
    ):
        authority = GatewayAuthority(database, trusted_source=trusted_source)
        metrics = Metrics()
        catalog = CatalogProvider(
            catalog_config or manifest,
            metrics,
            managed=ManagedCatalogAccess(
                authority,
                connectors,
                client_factory=connector_client or connectors.connect,
            ),
            usage=usage,
        )
        return build_app(
            Settings(profile=profile), catalog, metrics, authority=authority, usage=usage
        )

    return SimpleNamespace(
        build=build, database=database, connectors=connectors, manifest=manifest, upstream=inventory
    )


async def request(client, headers, *, tool=None, arguments=None, modern=False):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    if tool is not None:
        message["method"] = "tools/call"
        message["params"] = {"name": tool, "arguments": arguments or {}}
    if modern:
        version = "2026-07-28"
        message["params"]["_meta"] = {
            PROTOCOL_VERSION_META_KEY: version,
            CLIENT_CAPABILITIES_META_KEY: {},
        }
        headers = [*headers, ("mcp-protocol-version", version), ("mcp-method", message["method"])]
        if tool is not None:
            headers.append(("mcp-name", tool))
    return await client.post(
        "/mcp",
        headers=[("accept", "application/json, text/event-stream"), *headers],
        json=message,
    )


def bearer(user):
    return [("authorization", f"Bearer fixture-{user}")]


class FixtureUsage:
    def __init__(self):
        self.offline = False
        self.fail_admission_at = None
        self.fail_finish_at = None
        self.admission_attempts = 0
        self.finish_attempts = []
        self.finished = []
        self.on_admit = None
        self.closed = False

    async def check(self):
        if self.offline:
            raise UsageUnavailable("internal Redis diagnostic")

    async def admit(self, user_id):
        self.admission_attempts += 1
        if self.fail_admission_at == self.admission_attempts:
            raise UsageUnavailable("internal Redis diagnostic")
        if self.on_admit is not None:
            self.on_admit()
        return user_id, uuid4()

    async def finish(self, admission, outcome, duration_ms=None):
        self.finish_attempts.append((admission, outcome, duration_ms))
        if self.fail_finish_at == len(self.finished) + 1:
            raise UsageUnavailable("internal Redis diagnostic")
        self.finished.append((admission, outcome, duration_ms))

    async def close(self):
        self.closed = True


def route_upstream_http(monkeypatch, outbound):
    seen = []

    async def record_headers(scope, receive, send):
        if scope["type"] == "http":
            seen.append(Headers(scope=scope))
        await outbound(scope, receive, send)

    monkeypatch.setattr(
        upstream_client,
        "AsyncClient",
        partial(AsyncClient, transport=ASGITransport(app=record_headers)),
    )
    return seen


async def test_custom_http_header_isolated_between_users(managed_gateway, monkeypatch):
    outbound = managed_gateway.upstream.http_app(
        stateless_http=True, allowed_hosts=["fixtures.invalid"]
    )
    seen = route_upstream_http(monkeypatch, outbound)
    app = managed_gateway.build(connector_client=upstream_client.connect)
    async with (
        outbound.lifespan(outbound),
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        alice, bob = await asyncio.gather(
            *(
                request(
                    client,
                    [*bearer(user), ("x-api-key", "incoming-decoy"), ("x-fixture", "internal")],
                    tool="fixtures___read_inventory",
                    arguments={"project": "team"},
                )
                for user in ("alice", "bob")
            )
        )
    assert '"owner":"alice"' in alice.text
    assert '"owner":"bob"' in bob.text
    assert "outbound-" not in alice.text + bob.text
    assert {headers["x-api-key"] for headers in seen} == {"outbound-alice", "outbound-bob"}
    assert all(headers["host"] == "fixtures.invalid" for headers in seen)
    assert all("authorization" not in headers and "x-fixture" not in headers for headers in seen)


@pytest.mark.parametrize("managed", [False, True])
async def test_shared_catalog_uses_tool_allowlist_without_user_connections(
    managed_gateway, monkeypatch, managed
):
    outbound = managed_gateway.upstream.http_app(
        stateless_http=True, allowed_hosts=["fixtures.invalid"]
    )
    seen = route_upstream_http(monkeypatch, outbound)
    template = managed_gateway.manifest.upstreams[0].model_dump(mode="json")
    anonymous = {key: value for key, value in template.items() if key != "auth"}
    manifest = Manifest.model_validate(
        {
            "version": 1,
            "upstreams": [
                template
                | {
                    "id": "configured",
                    "namespace": "configured",
                    "auth": template["auth"] | {"token": "outbound-configured"},
                },
                anonymous | {"id": "anonymous", "namespace": "anonymous"},
            ],
        }
    )
    authority = GatewayAuthority(managed_gateway.database) if managed else None
    connections = managed_gateway.connectors
    # These manifest-owned sources require only account-level connector activation.
    connections.credentials.clear()
    access = ManagedCatalogAccess(authority, connections) if authority is not None else None
    metrics = Metrics()
    catalog = CatalogProvider(manifest, metrics, managed=access)
    app = build_app(Settings(), catalog, metrics, authority=authority)
    headers = bearer("alice") if managed else []
    async with (
        outbound.lifespan(outbound),
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        assert (await client.get("/health/ready")).status_code == 200
        if managed:
            before = await request(client, headers, tool="search", arguments={"query": "inventory"})
            assert "configured___read_inventory" not in before.text
            assert "anonymous___read_inventory" not in before.text
            remote_requests = len(seen)
            for source_id in ("configured", "anonymous"):
                denied = await request(
                    client,
                    headers,
                    tool=f"{source_id}___read_inventory",
                    arguments={"project": "team"},
                )
                assert '"isError":true' in denied.text
            assert len(seen) == remote_requests
            connections.active[managed_gateway.database.users["alice"]].update(
                {"configured", "anonymous"}
            )
        discovery = await request(client, headers, tool="search", arguments={"query": "inventory"})
        for owner in ("configured", "anonymous"):
            tool = f"{owner}___read_inventory"
            assert tool in discovery.text
            result = await request(client, headers, tool=tool, arguments={"project": "team"})
            assert f'"owner":"{owner}"' in result.text
            sandbox_result = await request(
                client,
                headers,
                tool="execute",
                arguments={"code": f"return await call_tool('{tool}', {{'project': 'elsewhere'}})"},
            )
            assert '"isError":true' not in sandbox_result.text
            assert "elsewhere" in sandbox_result.text
            remote_requests = len(seen)
            denied = await request(
                client,
                headers,
                tool=f"{owner}___unlisted_inventory",
                arguments={"project": "elsewhere"},
            )
            assert '"isError":true' in denied.text
            invalid_input = await request(client, headers, tool=tool, arguments={"project": 42})
            assert '"isError":true' in invalid_input.text
            assert len(seen) == remote_requests
        if managed:
            other = await request(
                client, bearer("bob"), tool="search", arguments={"query": "inventory"}
            )
            assert "configured___read_inventory" not in other.text
            assert "anonymous___read_inventory" not in other.text
    assert {headers.get("x-api-key") for headers in seen} == {"outbound-configured", None}


@pytest.mark.parametrize("profile", ["code", "search-only"])
async def test_personal_tools_are_hidden_and_not_called_until_connector_is_active(
    managed_gateway, profile
):
    app = managed_gateway.build(profile)
    connectors = managed_gateway.connectors
    alice = managed_gateway.database.users["alice"]
    tool = "fixtures___read_inventory"
    connectors.active[alice].discard("fixtures")
    search = "search" if profile == "code" else "search_tools"
    invocation = {"project": "team"}
    call = (
        (tool, invocation)
        if profile == "code"
        else ("call_tool", {"name": tool, "arguments": invocation})
    )
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        headers = bearer("alice")
        query = {"query": "inventory"}
        discovery = await request(client, headers, tool=search, arguments=query)
        assert tool not in discovery.text
        denied = await request(client, headers, tool=call[0], arguments=call[1])
        assert '"isError":true' in denied.text
        if profile == "code":
            schema = await request(client, headers, tool="get_schema", arguments={"tools": [tool]})
            assert "Read the inventory records" not in schema.text
            denied_execution = await request(
                client,
                headers,
                tool="execute",
                arguments={"code": f"return await call_tool('{tool}', {{'project': 'team'}})"},
            )
            assert '"isError":true' in denied_execution.text
        assert connectors.catalog_reads == []
        assert connectors.calls == []

        connectors.active[alice].add("other")
        wrong_source = await request(client, headers, tool=search, arguments=query)
        assert tool not in wrong_source.text
        assert connectors.catalog_reads == []

        connectors.active[alice] = {"fixtures"}
        discovery = await request(client, headers, tool=search, arguments=query)
        enabled_result = await request(client, headers, tool=call[0], arguments=call[1])
        assert tool in discovery.text
        assert '"owner":"alice"' in enabled_result.text
        assert connectors.catalog_reads == ["alice"]

        connectors.active[alice].clear()
        hidden = await request(client, headers, tool=search, arguments=query)
        assert tool not in hidden.text


@pytest.mark.parametrize("profile", ["code", "search-only"])
async def test_private_anonymous_connector_is_probed_only_for_its_owner(managed_gateway, profile):
    database = managed_gateway.database
    connectors = managed_gateway.connectors
    owner = database.users["alice"]
    source = managed_gateway.manifest.upstreams[0].model_copy(
        update={"auth": None, "owner_id": owner, "required": False}
    )
    snapshot = CatalogSnapshot({source.id: source}, {source.id: 1}, frozenset({source.id}))
    # Leave both users' synthetic active revisions in the fixture.
    connectors.credentials[owner] = replace(connectors.credentials[owner], token=None)
    authority = GatewayAuthority(database)
    metrics = Metrics()
    catalog = CatalogProvider(
        managed_gateway.manifest,
        metrics,
        managed=ManagedCatalogAccess(authority, connectors),
        load_catalog=AsyncMock(return_value=snapshot),
        client_factory=lambda _source: FixtureRemote(connectors, "outbound-alice"),
    )
    app = build_app(Settings(profile=profile), catalog, metrics, authority=authority)
    tool = "fixtures___read_inventory"
    search = "search" if profile == "code" else "search_tools"
    query = {"query": "inventory"}
    arguments = {"project": "team"}
    call = (
        (tool, arguments)
        if profile == "code"
        else ("call_tool", {"name": tool, "arguments": arguments})
    )
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        hidden = await request(client, bearer("bob"), tool=search, arguments=query)
        denied = await request(client, bearer("bob"), tool=call[0], arguments=call[1])
        assert tool not in hidden.text
        assert '"isError":true' in denied.text
        assert connectors.catalog_reads == []
        assert connectors.calls == []

        visible = await request(client, bearer("alice"), tool=search, arguments=query)
        result = await request(client, bearer("alice"), tool=call[0], arguments=call[1])
        assert tool in visible.text
        assert '"owner":"alice"' in result.text
        hidden = await request(client, bearer("bob"), tool=search, arguments=query)
        assert tool not in hidden.text
        assert connectors.catalog_reads == ["alice"]
        metrics_result = await client.get("/metrics")
        assert 'upstream="[private]"' in metrics_result.text
        assert 'upstream="fixtures"' not in metrics_result.text


@pytest.mark.parametrize("profile", ["code", "search-only"])
async def test_managed_discovery_and_dispatch_are_isolated(managed_gateway, monkeypatch, profile):
    monkeypatch.setattr(provider, "_PERSONAL_CACHE_SIZE", 1)
    app = managed_gateway.build(profile)
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        assert (await client.get("/health/ready")).status_code == 200
        assert (await request(client, [])).status_code == 401
        assert (await request(client, bearer("unknown"))).status_code == 401
        assert (await request(client, [("x-codemode-subject", "alice")])).status_code == 400
        assert (await request(client, [*bearer("alice"), *bearer("bob")])).status_code == 400

        direct_tool = "fixtures___read_inventory"
        invocation = {"project": "team"}
        if profile == "code":
            tool = direct_tool
            arguments = invocation
        else:
            tool = "call_tool"
            arguments = {"name": direct_tool, "arguments": invocation}
        alice, bob = await asyncio.gather(
            *(
                request(client, bearer(user), tool=tool, arguments=arguments)
                for user in ("alice", "bob")
            )
        )
        assert '"owner":"alice"' in alice.text
        assert '"owner":"bob"' in bob.text
        assert "outbound-" not in alice.text + bob.text

        managed_gateway.connectors.credentials.pop(managed_gateway.database.users["bob"])
        search = "search" if profile == "code" else "search_tools"
        discovery = {"query": "inventory"}
        alice, bob = await asyncio.gather(
            *(
                request(client, bearer(user), tool=search, arguments=discovery)
                for user in ("alice", "bob")
            )
        )
        assert direct_tool in alice.text
        assert direct_tool not in bob.text
        if profile == "code":
            schema = await request(
                client, bearer("bob"), tool="get_schema", arguments={"tools": [direct_tool]}
            )
            assert "Read the inventory records" not in schema.text
        by_name = await request(client, bearer("bob"), tool=direct_tool, arguments=invocation)
        assert '"owner"' not in by_name.text
        alternate = {"project": "elsewhere"}
        alternate_arguments = (
            alternate if profile == "code" else {"name": direct_tool, "arguments": alternate}
        )
        permitted = await request(client, bearer("alice"), tool=tool, arguments=alternate_arguments)
        assert '"owner":"alice"' in permitted.text
        assert len(managed_gateway.connectors.calls) == 3
        assert managed_gateway.connectors.calls[-1] == ("alice", "read_inventory", alternate)


@pytest.mark.parametrize("change", ["bearer", "connection"])
async def test_withdraw_access_between_calls_in_monty(managed_gateway, change):
    app = managed_gateway.build()
    managed_gateway.connectors.revoke_after_first = change == "bearer"
    managed_gateway.connectors.pause_after_first = change == "connection"
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        response = await request(
            client,
            bearer("alice"),
            tool="execute",
            arguments={
                "code": (
                    "await call_tool('fixtures___read_inventory', {'project': 'team'})\n"
                    "return await call_tool('fixtures___read_inventory', {'project': 'team'})"
                )
            },
        )
        assert '"isError":true' in response.text
        assert len(managed_gateway.connectors.calls) == 1
        assert (await request(client, bearer("alice"))).status_code == (
            401 if change == "bearer" else 200
        )


@pytest.mark.parametrize(
    "scenario", ["drift", "unreachable", "broken", "stale", "disabled_during_discovery"]
)
async def test_personal_catalog_failure_after_rotation_is_local(managed_gateway, scenario):
    app = managed_gateway.build()
    connectors = managed_gateway.connectors
    alice = managed_gateway.database.users["alice"]
    tool = "fixtures___read_inventory"
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        original = await request(client, bearer("alice"), tool=tool, arguments={"project": "team"})
        assert '"owner":"alice"' in original.text
        connectors.credentials[alice] = replace(connectors.credentials[alice], revision=2)
        if scenario == "drift":
            connectors.drifted.add("alice")
        elif scenario == "unreachable":
            connectors.unreachable.add("alice")
        elif scenario == "broken":
            connectors.broken_credentials.add(alice)
        elif scenario == "stale":
            connectors.stale_revisions.add(alice)
        else:
            connectors.disabled_during_discovery.add("alice")

        rejected, accepted = await asyncio.gather(
            *(
                request(client, bearer(user), tool="search", arguments={"query": "inventory"})
                for user in ("alice", "bob")
            )
        )
        assert tool not in rejected.text
        assert "private" not in rejected.text
        assert tool in accepted.text
        assert (await client.get("/health/ready")).status_code == 200
        denied = await request(client, bearer("alice"), tool=tool, arguments={"project": "team"})
        assert '"isError":true' in denied.text
        assert len(connectors.calls) == 1


@pytest.mark.parametrize("profile", ["code", "search-only"])
@pytest.mark.parametrize("trusted", [True, False])
async def test_usage_counts_only_dispatched_tools_for_the_mapped_user(
    managed_gateway, profile, trusted
):
    usage = FixtureUsage()
    app = managed_gateway.build(
        profile, trusted_source="fixture-proxy" if trusted else None, usage=usage
    )
    headers = [("x-codemode-subject", "alice")] if trusted else bearer("alice")
    tool = "fixtures___read_inventory"
    search = "search" if profile == "code" else "search_tools"
    direct = {"tool": tool, "arguments": {"project": "team"}}
    if profile == "search-only":
        direct = {
            "tool": "call_tool",
            "arguments": {"name": tool, "arguments": {"project": "team"}},
        }
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="https://localhost") as client,
    ):
        discovered = await request(client, headers, tool=search, arguments={"query": "inventory"})
        assert tool in discovered.text
        denied = await request(client, headers, tool="unapproved_tool", arguments={})
        assert '"isError":true' in denied.text
        assert usage.admission_attempts == 0
        called = await request(client, headers, **direct)
        assert '"owner":"alice"' in called.text
        if profile == "code":
            wrapped = await request(
                client,
                headers,
                tool="execute",
                arguments={
                    "code": (
                        f"first = await call_tool('{tool}', {{'project': 'first'}})\n"
                        f"second = await call_tool('{tool}', {{'project': 'second'}})\n"
                        "return [first, second]"
                    ),
                },
            )
            assert '"isError":true' not in wrapped.text

    expected = 3 if profile == "code" else 1
    assert usage.admission_attempts == len(usage.finished) == expected
    for (user_id, _), outcome, duration in usage.finished:
        assert user_id == managed_gateway.database.users["alice"]
        assert outcome == UsageOutcome.OK
        assert duration is not None
        assert duration >= 0
    assert usage.closed


@pytest.mark.parametrize("trusted", [True, False])
async def test_usage_unavailable_returns_502_without_affecting_readiness(managed_gateway, trusted):
    usage = FixtureUsage()
    usage.offline = True
    app = managed_gateway.build(trusted_source="fixture-proxy" if trusted else None, usage=usage)
    known = [("x-codemode-subject", "alice")] if trusted else bearer("alice")
    unknown = [("x-codemode-subject", "unknown")] if trusted else bearer("unknown")
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="https://localhost") as client,
    ):
        assert (await client.get("/health/ready")).status_code == 200
        assert (await request(client, unknown)).status_code == 401
        blocked = await request(client, known)
        assert blocked.status_code == 502
        assert blocked.json() == {"status": "usage_unavailable"}
        metrics = await client.get("/metrics")
        assert 'codemode_usage_redis_failures_total{phase="check"} 1.0' in metrics.text
        assert usage.admission_attempts == 0
        assert not managed_gateway.connectors.calls

        usage.offline = False
        recovered = await request(
            client, known, tool="fixtures___read_inventory", arguments={"project": "team"}
        )
        assert '"owner":"alice"' in recovered.text
    assert usage.admission_attempts == len(usage.finished) == 1


async def test_redis_admission_timeout_is_not_reported_as_an_upstream_timeout(managed_gateway):
    usage = FixtureUsage()

    async def stalled_admission(_user_id):
        await asyncio.sleep(0.1)
        raise UsageUnavailable("internal Redis diagnostic")

    usage.admit = stalled_admission
    source = managed_gateway.manifest.upstreams[0].model_copy(update={"timeout_seconds": 0.05})
    manifest = managed_gateway.manifest.model_copy(update={"upstreams": (source,)})
    app = managed_gateway.build(usage=usage, catalog_config=manifest)
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        blocked = await request(
            client,
            bearer("alice"),
            tool="fixtures___read_inventory",
            arguments={"project": "team"},
        )
        assert blocked.status_code == 502
        assert blocked.json() == {"status": "usage_unavailable"}
    assert not managed_gateway.connectors.calls


@pytest.mark.parametrize("failing_phase", ["admit", "finish"])
@pytest.mark.parametrize("modern", [True, False])
async def test_redis_failure_during_monty_blocks_later_dispatch_and_returns_502(
    managed_gateway, failing_phase, modern
):
    usage = FixtureUsage()
    if failing_phase == "admit":
        usage.fail_admission_at = 2
    else:
        usage.fail_finish_at = 2
    app = managed_gateway.build(usage=usage)
    code = (
        "first = await call_tool('fixtures___read_inventory', {'project': 'first'})\n"
        "try:\n"
        "    ignored = await call_tool('fixtures___read_inventory', {'project': 'second'})\n"
        "except Exception:\n"
        "    pass\n"
        "try:\n"
        "    ignored = await call_tool('fixtures___read_inventory', {'project': 'third'})\n"
        "except Exception:\n"
        "    pass\n"
        "return first"
    )
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        blocked = await request(
            client, bearer("alice"), tool="execute", arguments={"code": code}, modern=modern
        )
        assert blocked.status_code == 502
        assert blocked.json() == {"status": "usage_unavailable"}
        metrics = await client.get("/metrics")
        assert f'codemode_usage_redis_failures_total{{phase="{failing_phase}"}} 1.0' in metrics.text

    assert usage.admission_attempts == 2
    assert len(usage.finished) == 1
    projects = ["first"] if failing_phase == "admit" else ["first", "second"]
    dispatched = [arguments["project"] for _, _, arguments in managed_gateway.connectors.calls]
    assert dispatched == projects


async def test_usage_admission_rechecks_authorization_before_sending(managed_gateway):
    usage = FixtureUsage()
    usage.on_admit = lambda: managed_gateway.database.revoked.add("alice")
    app = managed_gateway.build(usage=usage)
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        denied = await request(
            client,
            bearer("alice"),
            tool="fixtures___read_inventory",
            arguments={"project": "team"},
        )
        assert denied.status_code == 200
        assert '"isError":true' in denied.text
    assert usage.admission_attempts == 1
    assert len(usage.finished) == 1
    assert usage.finished[0][1:] == (UsageOutcome.NOT_DISPATCHED, None)
    assert not managed_gateway.connectors.calls


@pytest.mark.parametrize("outcome", [UsageOutcome.ERROR, UsageOutcome.TIMEOUT])
async def test_usage_records_outcomes_of_dispatched_failures(managed_gateway, monkeypatch, outcome):
    async def upstream_failure(*_args):
        if outcome == UsageOutcome.TIMEOUT:
            raise TimeoutError
        return CallToolResult(content=[], is_error=True)

    monkeypatch.setattr(FixtureRemote, "call_tool_mcp", upstream_failure)
    usage = FixtureUsage()
    app = managed_gateway.build(usage=usage)
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        response = await request(
            client,
            bearer("alice"),
            tool="fixtures___read_inventory",
            arguments={"project": "team"},
        )
        assert response.status_code == 200
        assert '"isError":true' in response.text

    assert len(usage.finished) == 1
    _, recorded_outcome, duration = usage.finished[0]
    assert recorded_outcome == outcome
    assert duration is not None
    assert duration >= 0


@pytest.mark.parametrize("redis_recovers", [True, False])
async def test_usage_records_cancellation_of_dispatched_tool(
    managed_gateway, monkeypatch, redis_recovers
):
    dispatched = asyncio.Event()

    async def long_running_call(*_args):
        dispatched.set()
        await asyncio.Future()

    monkeypatch.setattr(FixtureRemote, "call_tool_mcp", long_running_call)
    usage = FixtureUsage()
    if not redis_recovers:
        usage.fail_finish_at = 1
    app = managed_gateway.build(usage=usage)
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        task = asyncio.create_task(
            request(
                client,
                bearer("alice"),
                tool="fixtures___read_inventory",
                arguments={"project": "team"},
            )
        )
        try:
            await asyncio.wait_for(dispatched.wait(), 2)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    assert usage.admission_attempts == 1
    assert len(usage.finish_attempts) == 1
    if not redis_recovers:
        assert not usage.finished
    else:
        assert usage.finished == usage.finish_attempts
    _, outcome, duration = usage.finish_attempts[0]
    assert outcome == UsageOutcome.CANCELLED
    assert duration is not None
    assert duration >= 0


@pytest.mark.parametrize("failure", [RuntimeError, TimeoutError])
async def test_usage_does_not_count_an_upstream_handshake_failure(
    managed_gateway, monkeypatch, failure
):
    async def handshake_failure(_self):
        raise failure("internal upstream diagnostic")

    usage = FixtureUsage()
    app = managed_gateway.build(usage=usage)
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        headers = bearer("alice")
        # Populate the catalog cache before simulating a dispatch-time connection failure.
        search = await request(client, headers, tool="search", arguments={"query": "inventory"})
        assert "fixtures___read_inventory" in search.text
        monkeypatch.setattr(FixtureRemote, "__aenter__", handshake_failure)
        refused = await request(
            client,
            headers,
            tool="fixtures___read_inventory",
            arguments={"project": "team"},
        )
        assert refused.status_code == 200
        assert '"isError":true' in refused.text
        assert "internal upstream diagnostic" not in refused.text

    assert usage.admission_attempts == 0
    assert not usage.finished
    assert not managed_gateway.connectors.calls


async def test_trusted_header_requires_transport_and_a_single_mapped_identity(managed_gateway):
    app = managed_gateway.build(trusted_source="fixture-proxy")
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="https://localhost") as client,
    ):
        user = [("x-codemode-subject", "alice")]
        args = {"tool": "fixtures___read_inventory", "arguments": {"project": "team"}}
        assert '"owner":"alice"' in (await request(client, user, **args)).text
        assert (await request(client, [*user, *user])).status_code == 401
        assert (await request(client, [*user, *bearer("alice")])).status_code == 401
        assert (await request(client, [("x-codemode-subject", "alice,bob")])).status_code == 401
        assert (await request(client, [("x-codemode-subject", "eve")])).status_code == 401
        assert (await request(client, bearer("alice"))).status_code == 401
        managed_gateway.database.suspended.add("bob")
        assert (await request(client, [("x-codemode-subject", "bob")])).status_code == 401
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://localhost"
        ) as plain:
            assert (await request(plain, user)).status_code == 401


async def test_authentication_outage_is_distinct_from_invalid_bearer(managed_gateway):
    app = managed_gateway.build()
    managed_gateway.database.unavailable = True
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        assert (await client.get("/health/ready")).status_code == 503
        result = await request(client, bearer("alice"))
        assert result.status_code == 503
        assert "private database diagnostic" not in result.text


async def test_valid_bearer_without_required_scope_is_forbidden(managed_gateway):
    app = managed_gateway.build()
    managed_gateway.database.scopes["alice"] = "mcp:limited"
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        forbidden = await request(client, bearer("alice"))
        assert forbidden.status_code == 403
        assert "insufficient_scope" in forbidden.headers["www-authenticate"]
        assert (await request(client, bearer("bob"))).status_code == 200


async def test_personal_catalog_cannot_run_without_access_controls(managed_gateway):
    with pytest.raises(ValueError, match="require managed authentication"):
        CatalogProvider(managed_gateway.manifest, Metrics())


async def test_connector_lookup_failure_does_not_expose_tools(managed_gateway):
    app = managed_gateway.build()
    managed_gateway.connectors.lookup_unavailable = True
    async with (
        app.lifespan(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client,
    ):
        response = await request(
            client, bearer("alice"), tool="search", arguments={"query": "inventory"}
        )
        assert response.status_code == 200
        assert "fixtures___read_inventory" not in response.text
        assert "private connector lookup error" not in response.text
        assert (await client.get("/health/ready")).status_code == 200


async def test_authority_cannot_validate_the_other_profile(managed_gateway):
    database = managed_gateway.database
    bearer_authority = GatewayAuthority(database)
    trusted_authority = GatewayAuthority(database, trusted_source="fixture-proxy")
    alice = BearerPrincipal(database.users["alice"], database.tokens["alice"])

    assert await trusted_authority.verify_token("fixture-alice") is None
    assert await bearer_authority.trusted_principal("alice") is None
    assert not await trusted_authority.is_current(alice)


@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("revoked", "identity is no longer authorized"),
        ("paused", "connector is unavailable"),
        ("disabled", "connector is unavailable"),
        ("schema-drift", "no longer approved"),
        ("rotated", "connector authorization has changed"),
        ("vault", "connector authorization is unavailable"),
    ],
)
async def test_resolved_tool_cannot_outlive_its_access(
    managed_gateway, monkeypatch, scenario, error
):
    connectors = managed_gateway.connectors
    database = managed_gateway.database
    alice = BearerPrincipal(database.users["alice"], database.tokens["alice"])
    if scenario == "schema-drift":
        monkeypatch.setattr(provider, "_PERSONAL_CACHE_SIZE", 0)

    class FixtureAuthority:
        def principal(self):
            return alice

        async def is_current(self, _principal):
            return "alice" not in database.revoked

    catalog = CatalogProvider(
        managed_gateway.manifest,
        Metrics(),
        managed=ManagedCatalogAccess(
            FixtureAuthority(), connectors, client_factory=connectors.connect
        ),
    )
    tool = await catalog.get_tool("fixtures___read_inventory")
    assert tool is not None
    if scenario == "revoked":
        database.revoked.add("alice")
    elif scenario == "paused":
        connectors.active[alice.user_id].discard("fixtures")
    elif scenario == "disabled":
        connectors.credentials.pop(alice.user_id)
    elif scenario == "schema-drift":
        connectors.drifted.add("alice")
    elif scenario == "rotated":

        async def replacement(user_id, _upstream_id):
            return replace(connectors.credentials[user_id], revision=2)

        monkeypatch.setattr(connectors, "credential", replacement)
    else:
        connectors.broken_credentials.add(alice.user_id)

    with pytest.raises(ToolError, match=error):
        await tool.run({"project": "team"})
    assert connectors.calls == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("paused", {"technical___read_inventory"}),
        ("recreated", {"technical___read_inventory"}),
        ("lookup-failed", set()),
        ("revoked", set()),
    ],
)
async def test_warm_discovery_rechecks_personal_connections_and_identity(
    managed_gateway, monkeypatch, change, expected
):
    database = managed_gateway.database
    connections = managed_gateway.connectors
    alice = BearerPrincipal(database.users["alice"], database.tokens["alice"])
    authority = SimpleNamespace(principal=lambda: alice, is_current=AsyncMock(return_value=True))
    (personal,) = managed_gateway.manifest.upstreams
    technical = personal.model_copy(
        update={"id": "technical", "namespace": "technical", "auth": None}
    )
    manifest = managed_gateway.manifest.model_copy(update={"upstreams": (personal, technical)})
    connections.active[alice.user_id].add("technical")
    catalog = CatalogProvider(
        manifest,
        Metrics(),
        client_factory=lambda _source: Client(managed_gateway.upstream),
        managed=ManagedCatalogAccess(authority, connections, client_factory=connections.connect),
    )
    await catalog.refresh()
    assert {tool.name for tool in await catalog.list_tools()} == {
        "fixtures___read_inventory",
        "technical___read_inventory",
    }

    read_available = connections.available
    reads = 0

    async def availability_changing_during_request(user_id):
        nonlocal reads
        reads += 1
        if reads == 1:
            return await read_available(user_id)
        if change == "paused":
            current = await read_available(user_id)
            current.pop("fixtures", None)
            return current
        if change == "lookup-failed":
            raise RuntimeError("private connector lookup error")
        if change == "recreated":
            connections.credentials[user_id] = replace(
                connections.credentials[user_id], connection_id=uuid4()
            )
        if change == "revoked":
            authority.is_current.return_value = False
        return await read_available(user_id)

    monkeypatch.setattr(connections, "available", availability_changing_during_request)
    assert {tool.name for tool in await catalog.list_tools()} == expected
    assert reads == 2


async def test_identity_revoked_during_discovery_cannot_inspect_personal_upstream(managed_gateway):
    connectors = managed_gateway.connectors
    database = managed_gateway.database
    alice = BearerPrincipal(database.users["alice"], database.tokens["alice"])
    authority = SimpleNamespace(
        principal=lambda: alice, is_current=AsyncMock(side_effect=[True, False, False])
    )
    catalog = CatalogProvider(
        managed_gateway.manifest,
        Metrics(),
        managed=ManagedCatalogAccess(authority, connectors, client_factory=connectors.connect),
    )
    assert await catalog.list_tools() == ()
    assert connectors.catalog_reads == []


async def test_concurrent_personal_discovery_reuses_catalog_after_waiting_for_inspection_slot(
    managed_gateway, monkeypatch
):
    connectors = managed_gateway.connectors
    database = managed_gateway.database
    alice = BearerPrincipal(database.users["alice"], database.tokens["alice"])
    authority = SimpleNamespace(principal=lambda: alice, is_current=AsyncMock(return_value=True))
    catalog = CatalogProvider(
        managed_gateway.manifest,
        Metrics(),
        managed=ManagedCatalogAccess(authority, connectors, client_factory=connectors.connect),
    )
    waiting_for_slot = asyncio.Event()
    inspect = FixtureRemote.list_tools

    class ObservedSlot(asyncio.Semaphore):
        async def acquire(self):
            if self.locked():
                waiting_for_slot.set()
            return await super().acquire()

    async def upstream_inspection(remote):
        await waiting_for_slot.wait()
        return await inspect(remote)

    monkeypatch.setattr(catalog, "_inspection_slots", ObservedSlot(1))
    monkeypatch.setattr(FixtureRemote, "list_tools", upstream_inspection)
    async with asyncio.timeout(1):
        left, right = await asyncio.gather(catalog.list_tools(), catalog.list_tools())
    expected_names = ["fixtures___read_inventory"]
    assert [tool.name for tool in left] == [tool.name for tool in right] == expected_names
    assert connectors.catalog_reads == ["alice"]


async def test_recreated_connection_with_same_revision_uses_new_schema_and_rejects_old_wrapper(
    managed_gateway, monkeypatch
):
    connections = managed_gateway.connectors
    database = managed_gateway.database
    alice = BearerPrincipal(database.users["alice"], database.tokens["alice"])
    authority = SimpleNamespace(principal=lambda: alice, is_current=AsyncMock(return_value=True))
    catalog = CatalogProvider(
        managed_gateway.manifest,
        Metrics(),
        managed=ManagedCatalogAccess(authority, connections, client_factory=connections.connect),
    )

    name = "fixtures___read_inventory"
    original_tool = await catalog.get_tool(name)
    assert original_tool is not None
    previous = connections.credentials.pop(alice.user_id)
    sample = "outbound-replacement"
    new_credential = replace(previous, token=sample, connection_id=uuid4())
    connections.credentials[alice.user_id] = new_credential
    new_description = "Read records from the replacement connection."
    previous_list_tools = FixtureRemote.list_tools

    async def catalog_for_connection(remote):
        tools = await previous_list_tools(remote)
        if remote.token == new_credential.token:
            return [tool.model_copy(update={"description": new_description}) for tool in tools]
        return tools

    monkeypatch.setattr(FixtureRemote, "list_tools", catalog_for_connection)
    current_tool = await catalog.get_tool(name)
    assert current_tool is not None
    assert current_tool.description == new_description
    with pytest.raises(ToolError, match="connector authorization has changed"):
        await original_tool.run({"project": "team"})
    assert connections.calls == []
    await current_tool.run({"project": "team"})
    assert connections.calls == [("replacement", "read_inventory", {"project": "team"})]


@pytest.mark.parametrize("change", ["connector", "activation", "identity"])
async def test_pause_between_upstream_initialization_and_tool_dispatch(
    managed_gateway, monkeypatch, change
):
    connections = managed_gateway.connectors
    database = managed_gateway.database
    alice = BearerPrincipal(database.users["alice"], database.tokens["alice"])
    authority = SimpleNamespace(principal=lambda: alice, is_current=AsyncMock(return_value=True))
    catalog = CatalogProvider(
        managed_gateway.manifest,
        Metrics(),
        managed=ManagedCatalogAccess(authority, connections, client_factory=connections.connect),
    )
    tool = await catalog.get_tool("fixtures___read_inventory")
    assert tool is not None

    async def initialize_and_pause(remote):
        if change == "connector":
            connections.credentials.pop(alice.user_id)
        elif change == "activation":
            connections.active[alice.user_id].discard("fixtures")
        else:
            authority.is_current.return_value = False
        return remote

    monkeypatch.setattr(FixtureRemote, "__aenter__", initialize_and_pause)
    with pytest.raises(ToolError, match="connector authorization has changed"):
        await tool.run({"project": "team"})
    assert connections.calls == []


def test_trusted_header_target_requires_a_dedicated_tls_configuration(tmp_path):
    database = tmp_path / "database-url"
    database.write_text("postgresql://localhost/unused\n", encoding="utf-8")
    shared = {
        "database_url_file": database,
        "fernet_keyring_file": Path("keyring"),
    }
    assert ManagedSettings(auth_mode="bearer", **shared).resolve_database_url() == (
        "postgresql://localhost/unused"
    )
    with pytest.raises(ValidationError, match="requires a source and mTLS"):
        ManagedSettings(auth_mode="trusted_header", trusted_source="proxy", **shared)
    with pytest.raises(ValidationError, match="require trusted header"):
        ManagedSettings(auth_mode="bearer", trusted_source="proxy", **shared)
    with pytest.raises(ValidationError, match="exactly one database URL"):
        ManagedSettings(auth_mode="bearer", database_url="fixture", **shared)
    with pytest.raises(ValidationError, match="both a certificate and a private key"):
        ManagedSettings(auth_mode="bearer", mcp_tls_cert_file=Path("certificate"), **shared)
