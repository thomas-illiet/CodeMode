import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp_types import CallToolResult, TextContent, ToolAnnotations

from code_mode_gateway.catalog import published
from code_mode_gateway.catalog.config import Manifest, Upstream
from code_mode_gateway.catalog.provider import CatalogProvider
from code_mode_gateway.catalog.published import CatalogSnapshot, PublishedCatalog
from code_mode_gateway.catalog.selection import schema_validator, validated_readonly_tools
from code_mode_gateway.catalog.tool import MAX_UPSTREAM_RESULT_BYTES, ApprovedRemoteTool
from code_mode_gateway.demo import build_demo
from code_mode_gateway.observability.metrics import Metrics
from code_mode_gateway.persistence import Database


def manifest_for(selectors, *, required=True, timeout=0.5):
    return Manifest.model_validate(
        {
            "version": 1,
            "upstreams": [
                {
                    "id": "inventory",
                    "namespace": "inventory",
                    "url": "http://inventory/mcp",
                    "required": required,
                    "timeout_seconds": timeout,
                    "allowed_tools": selectors,
                }
            ],
        },
    )


def test_anonymous_profile_reconstruction_omits_the_authentication_field():
    profile = manifest_for([{"name": "get_asset"}]).upstreams[0]
    reconstructed = published._define(  # noqa: SLF001 - exercise the reconstruction boundary
        profile,
        {
            "id": "published-inventory",
            "namespace": "published-inventory",
            "label": "Published inventory",
            "description": "",
            "icon": None,
            "tags": (),
            "allowed_tools": [{"name": "get_asset"}],
        },
    )

    assert reconstructed.auth is None
    assert "auth" not in reconstructed.model_dump(mode="json")
    assert reconstructed.url == profile.url


async def test_published_catalog_changes_invalidate_an_existing_workspace_tool():
    async with Client(build_demo("inventory")) as client:
        (remote_tool,) = await client.list_tools()
    manifest = manifest_for([{"name": remote_tool.name}])
    source = manifest.upstreams[0]
    upstream = AsyncMock()
    upstream.__aenter__.return_value = upstream
    upstream.list_tools.return_value = [remote_tool]
    snapshot = AsyncMock(
        return_value=CatalogSnapshot({source.id: source}, {source.id: 1}, frozenset({source.id})),
    )
    catalog = CatalogProvider(
        manifest, Metrics(), client_factory=lambda _source: upstream, load_catalog=snapshot
    )
    await catalog.refresh()
    resolved = await catalog.get_tool("inventory___get_asset")
    assert resolved is not None
    snapshot.return_value = CatalogSnapshot({source.id: source}, {source.id: 2}, frozenset())
    with pytest.raises(ToolError, match="definition has changed"):
        await resolved.run({"asset_id": "asset-001"})
    assert await catalog.list_tools() == ()
    assert catalog.ready
    upstream.call_tool_mcp.assert_not_awaited()


def test_approved_profiles_report_tls_material_presence_without_exposing_paths(tmp_path):
    cert, key, ca = (tmp_path / name for name in ("client.pem", "client.key", "ca.pem"))
    cert.touch()
    key.touch()
    manifest = manifest_for([{"name": "get_asset"}])
    (plain,) = manifest.upstreams
    secure = Upstream.model_validate(
        plain.model_dump()
        | {
            "id": "secure",
            "namespace": "secure",
            "url": "https://inventory:8443/private/mcp",
            "tls": {"client_cert_file": cert, "client_key_file": key, "ca_file": ca},
        }
    )
    catalog = PublishedCatalog(Mock(spec=Database), Manifest(version=1, upstreams=(plain, secure)))
    anonymous, tls = catalog.approved_profiles()
    assert anonymous.tls_material_available is None
    assert tls.endpoint == "https://inventory:8443/private/mcp"
    assert tls.tls_material_available is False
    assert str(tmp_path) not in repr(tls)
    ca.touch()
    assert catalog.approved_profiles()[1].tls_material_available is True


async def test_catalog_refresh_is_coalesced_and_fails_closed_on_database_outage():
    async with Client(build_demo("inventory")) as client:
        (remote_tool,) = await client.list_tools()
    manifest = manifest_for([{"name": remote_tool.name}])
    (source,) = manifest.upstreams
    snapshot = CatalogSnapshot({source.id: source}, {source.id: 1}, frozenset({source.id}))
    inspection_started = asyncio.Event()
    second_refresh_started = asyncio.Event()
    load = AsyncMock()

    async def load_snapshot():
        if load.await_count == 3:
            second_refresh_started.set()
        return snapshot

    async def list_remote_tools():
        inspection_started.set()
        await second_refresh_started.wait()
        return [remote_tool]

    load.side_effect = load_snapshot
    upstream = AsyncMock()
    upstream.__aenter__.return_value = upstream
    upstream.list_tools.side_effect = list_remote_tools
    catalog = CatalogProvider(
        manifest, Metrics(), client_factory=lambda _source: upstream, load_catalog=load
    )

    async def query_during_inspection():
        await inspection_started.wait()
        return await catalog.list_tools()

    async with asyncio.timeout(1):
        first, second = await asyncio.gather(catalog.list_tools(), query_during_inspection())
    expected_names = ["inventory___get_asset"]
    assert [tool.name for tool in first] == [tool.name for tool in second] == expected_names
    upstream.list_tools.assert_awaited_once()
    await catalog.refresh()
    assert upstream.list_tools.await_count == 2
    assert catalog.ready

    load.side_effect = RuntimeError("Private PostgreSQL driver diagnostic")
    assert await catalog.list_tools() == ()
    assert not catalog.ready
    assert upstream.list_tools.await_count == 2
    load.side_effect = load_snapshot
    assert [tool.name for tool in await catalog.list_tools()] == expected_names
    assert catalog.ready


async def test_refresh_recovers_and_call_failures_are_sanitized():
    demo = build_demo("inventory")
    async with Client(demo) as client:
        (remote_tool,) = await client.list_tools()
    manifest = manifest_for([{"name": remote_tool.name}], timeout=0.05)
    available = asyncio.Event()
    ready = asyncio.Event()

    class FixtureClient:
        async def __aenter__(self):
            if not available.is_set():
                raise RuntimeError("fixture diagnostic")
            return self

        async def __aexit__(self, *_exc):
            return None

        async def list_tools(self):
            return [remote_tool]

        async def call_tool_mcp(self, _name, arguments):
            if arguments["asset_id"] == "wait":
                await asyncio.Event().wait()
            raise RuntimeError("fixture diagnostic")

    class NotifyingCatalog(CatalogProvider):
        async def refresh(self):
            await super().refresh()
            if self.ready:
                ready.set()

    metrics = Metrics()
    catalog = NotifyingCatalog(
        manifest, metrics, client_factory=lambda _source: FixtureClient(), refresh_seconds=0.01
    )
    async with catalog.lifespan():
        assert not catalog.ready
        available.set()
        await asyncio.wait_for(ready.wait(), timeout=1)
        tool = await catalog.get_tool("inventory___get_asset")
        assert tool is not None
        with pytest.raises(ToolError, match=r"^The upstream timed out"):
            await tool.run({"asset_id": "wait"})
        with pytest.raises(ToolError, match=r"^The upstream tool is unavailable"):
            await tool.run({"asset_id": "error"})


@pytest.mark.parametrize(
    "scenario", ["duplicate", "destructive", "writes", "no-annotation", "no-hint", "invalid-schema"]
)
async def test_refresh_rejects_invalid_tools(scenario):
    async with Client(build_demo("inventory")) as client:
        (remote,) = await client.list_tools()
    if scenario == "destructive":
        remote = remote.model_copy(
            update={"annotations": ToolAnnotations(read_only_hint=True, destructive_hint=True)}
        )
    if scenario == "writes":
        remote = remote.model_copy(update={"annotations": ToolAnnotations(read_only_hint=False)})
    if scenario == "no-annotation":
        remote = remote.model_copy(update={"annotations": None})
    if scenario == "no-hint":
        remote = remote.model_copy(update={"annotations": ToolAnnotations(destructive_hint=False)})
    if scenario == "invalid-schema":
        remote = remote.model_copy(update={"input_schema": {"type": "invalid"}})
    manifest = manifest_for([{"name": remote.name}])
    responses = [remote]
    if scenario == "duplicate":
        responses.append(remote.model_copy(update={"annotations": None}))

    class FixtureClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        async def list_tools(self):
            return responses

    catalog = CatalogProvider(manifest, Metrics(), client_factory=lambda _source: FixtureClient())
    await catalog.refresh()
    assert not catalog.ready
    assert not await catalog.list_tools()


async def test_refresh_requires_all_names_and_at_least_one_admissible_regex_match():
    async with Client(build_demo("inventory")) as client:
        (remote,) = await client.list_tools()
    responses = [
        remote,
        remote.model_copy(update={"name": "lookup_owner"}),
        remote.model_copy(
            update={"name": "lookup_disabled", "annotations": ToolAnnotations(read_only_hint=False)}
        ),
    ]
    fixture = AsyncMock()
    fixture.__aenter__.return_value = fixture
    fixture.list_tools.return_value = responses
    manifest = manifest_for([{"names": ["get_asset", "lookup_owner"]}, {"regex": r"lookup_[a-z]+"}])
    catalog = CatalogProvider(manifest, Metrics(), client_factory=lambda _source: fixture)

    await catalog.refresh()
    assert catalog.ready
    assert {tool.name for tool in await catalog.list_tools()} == {
        "inventory___get_asset",
        "inventory___lookup_owner",
    }

    responses.remove(responses[1])
    await catalog.refresh()
    assert not catalog.ready
    assert {tool.name for tool in await catalog.list_tools()} == {"inventory___get_asset"}

    regex_required = manifest_for([{"name": "get_asset"}, {"regex": r"lookup_[a-z]+"}])
    catalog = CatalogProvider(regex_required, Metrics(), client_factory=lambda _source: fixture)
    await catalog.refresh()
    assert not catalog.ready
    responses.append(remote.model_copy(update={"name": "lookup_project"}))
    await catalog.refresh()
    assert catalog.ready


async def test_refresh_replaces_the_schema_of_an_admitted_tool():
    async with Client(build_demo("inventory")) as client:
        (remote,) = await client.list_tools()
    fixture = AsyncMock()
    fixture.__aenter__.return_value = fixture
    fixture.list_tools.return_value = [remote]
    catalog = CatalogProvider(
        manifest_for([{"name": remote.name}]), Metrics(), client_factory=lambda _source: fixture
    )

    await catalog.refresh()
    assert catalog.ready
    before = await catalog.get_tool("inventory___get_asset")
    assert before is not None
    assert "asset_id" in before.parameters["properties"]

    schema = {"type": "object", "properties": {"asset_name": {"type": "string"}}}
    fixture.list_tools.return_value = [remote.model_copy(update={"input_schema": schema})]
    await catalog.refresh()
    assert catalog.ready
    after = await catalog.get_tool("inventory___get_asset")
    assert after is not None
    assert after.parameters == schema


async def test_shared_selection_and_provider_publish_only_validated_schemas():
    async with Client(build_demo("inventory")) as client:
        (remote,) = await client.list_tools()

    responses = [
        remote,
        remote.model_copy(update={"name": "unlisted"}),
        remote.model_copy(update={"name": "lookup_duplicate"}),
        remote.model_copy(update={"name": "lookup_duplicate", "annotations": None}),
        remote.model_copy(update={"name": "lookup_unknown", "annotations": None}),
        remote.model_copy(update={"name": "lookup_invalid_description", "description": 42}),
        remote.model_copy(
            update={"name": "lookup_input", "input_schema": {"type": "not-a-json-schema-type"}}
        ),
        remote.model_copy(
            update={"name": "lookup_output", "output_schema": {"type": "not-a-json-schema-type"}}
        ),
    ]
    manifest = manifest_for([{"name": "get_asset"}, {"regex": "lookup_.*"}])
    (source,) = manifest.upstreams
    (eligible,) = validated_readonly_tools(source, responses)
    assert eligible.tool is remote
    assert eligible.name == "inventory___get_asset"
    assert eligible.input_validator.is_valid({"asset_id": "asset-001"})
    assert not eligible.input_validator.is_valid({"asset_id": 1})
    assert eligible.output_validator is not None
    assert not eligible.output_validator.is_valid({})

    fixture = AsyncMock()
    fixture.__aenter__.return_value = fixture
    fixture.list_tools.return_value = responses
    catalog = CatalogProvider(manifest, Metrics(), client_factory=lambda _source: fixture)
    await catalog.refresh()
    assert not catalog.ready
    (published,) = await catalog.list_tools()
    assert published.name == eligible.name
    assert published.parameters == eligible.tool.input_schema
    assert published.output_schema == eligible.tool.output_schema


async def test_shared_selection_bounds_qualified_tool_names_and_preserves_valid_peers():
    async with Client(build_demo("inventory")) as client:
        (remote,) = await client.list_tools()

    raw_source = manifest_for([{"regex": "a+"}]).model_dump(mode="json")
    raw_source["upstreams"][0]["namespace"] = "n" * 32
    manifest = Manifest.model_validate(raw_source)
    (source,) = manifest.upstreams
    edge_length = 125 - len(source.namespace)
    edge = remote.model_copy(update={"name": "a" * edge_length})
    over = remote.model_copy(update={"name": "a" * (edge_length + 1)})
    responses = [edge, over]
    (eligible,) = validated_readonly_tools(source, responses)
    assert eligible.tool is edge
    assert len(eligible.name) == 128

    fixture = AsyncMock()
    fixture.__aenter__.return_value = fixture
    fixture.list_tools.return_value = responses
    catalog = CatalogProvider(manifest, Metrics(), client_factory=lambda _source: fixture)
    await catalog.refresh()
    assert catalog.ready
    (published,) = await catalog.list_tools()
    assert published.name == eligible.name


def bound_tool(result, *, input_schema=None, output_schema=None):
    tool = ApprovedRemoteTool(
        name="fixture___read",
        parameters=input_schema or {"type": "object"},
        output_schema=output_schema,
    )
    invoke = AsyncMock(return_value=result)
    tool.bind(
        invoke,
        input_validator=schema_validator(tool.parameters),
        output_validator=schema_validator(output_schema) if output_schema is not None else None,
    )
    return tool, invoke


async def test_upstream_text_and_scalar_are_preserved():
    tool, _ = bound_tool(CallToolResult(content=[TextContent(type="text", text="fixture")]))
    assert (await tool.run({})).content[0].text == "fixture"
    tool, _ = bound_tool(
        CallToolResult(content=[], structured_content=42), output_schema={"type": "integer"}
    )
    assert (await tool.run({})).structured_content == 42


async def test_result_guard_distinguishes_errors_invalid_output_and_size():
    error, _ = bound_tool(CallToolResult(content=[], is_error=True))
    with pytest.raises(ToolError, match="could not complete"):
        await error.run({})
    invalid, _ = bound_tool(
        CallToolResult(content=[], structured_content={}), output_schema={"type": "integer"}
    )
    with pytest.raises(ToolError, match="approved output schema"):
        await invalid.run({})
    oversized, _ = bound_tool(
        CallToolResult(content=[TextContent(type="text", text="a" * MAX_UPSTREAM_RESULT_BYTES)])
    )
    with pytest.raises(ToolError, match="too large"):
        await oversized.run({})


async def test_argument_schema_does_not_fetch_remote_refs():
    tool, invoke = bound_tool(
        CallToolResult(content=[]), input_schema={"$ref": "https://fixture.invalid/schema.json"}
    )
    with pytest.raises(ToolError, match="approved input schema could not be validated"):
        await tool.run({})
    invoke.assert_not_awaited()
