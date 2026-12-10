from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from httpx2 import ASGITransport, AsyncClient
from mcp_types import ToolAnnotations
from pydantic import ValidationError

from code_mode_gateway.catalog.config import Manifest, load_manifest
from code_mode_gateway.catalog.provider import CatalogProvider
from code_mode_gateway.demo import build_demo
from code_mode_gateway.observability.metrics import Metrics
from code_mode_gateway.transport.server import build_app, build_server
from code_mode_gateway.transport.settings import Settings

DEMO_MANIFEST = Path("config/demo.yaml")


@pytest.fixture
def demos():
    return {"inventory": build_demo("inventory"), "support": build_demo("support")}


@pytest.fixture
def gateway(demos):
    metrics = Metrics()
    catalog = CatalogProvider(
        load_manifest(DEMO_MANIFEST),
        metrics,
        client_factory=lambda source: Client(demos[source.id]),
    )
    return catalog, metrics


async def test_public_contract_and_two_upstream_workflow(gateway, demos):
    @demos["inventory"].tool
    def unapproved() -> str:
        return "fixture excluded from the manifest"

    catalog, metrics = gateway
    async with Client(build_server("code", catalog, metrics)) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        assert tools.keys() == {"search", "get_schema", "execute"}
        assert tools["search"].input_schema["properties"]["query"]["type"] == "string"
        assert tools["execute"].input_schema["required"] == ["code"]
        search = await client.call_tool("search", {"query": "inventory asset"})
        assert "inventory___get_asset" in search.data
        assert "unapproved" not in search.data
        schema = await client.call_tool("get_schema", {"tools": ["inventory___get_asset"]})
        assert "asset_id" in schema.data
        result = await client.call_tool(
            "execute",
            {
                "code": """
asset = await call_tool('inventory___get_asset', {'asset_id': 'asset-001'})
ticket = await call_tool('support___get_ticket', {'ticket_id': asset['ticket_id']})
return {'status': ticket['status']}
"""
            },
        )
        assert result.data == {"status": "open"}
        with pytest.raises(ToolError, match=r"(?i)unknown|not found"):
            await client.call_tool("inventory___unapproved")
        with pytest.raises(ToolError, match=r"(?i)unknown|not found|execution"):
            await client.call_tool(
                "execute", {"code": "return await call_tool('inventory___unapproved', {})"}
            )
        with pytest.raises(ToolError, match="upstream tool"):
            await client.call_tool("inventory___get_asset", {"asset_id": "unknown-demo"})
        with pytest.raises(ToolError, match=r"(?i)arguments|required"):
            await client.call_tool("inventory___get_asset", {})


async def test_search_only_retains_policy(gateway):
    catalog, metrics = gateway
    async with Client(build_server("search-only", catalog, metrics)) as client:
        assert {tool.name for tool in await client.list_tools()} == {"search_tools", "call_tool"}
        result = await client.call_tool(
            "call_tool", {"name": "inventory___get_asset", "arguments": {"asset_id": "asset-001"}}
        )
        assert result.data["ticket_id"] == "SUP-101"
        with pytest.raises(ToolError, match="Error calling tool 'call_tool'"):
            await client.call_tool("call_tool", {"name": "inventory___unapproved", "arguments": {}})


async def test_public_prefix_keeps_original_separator_and_routes_homonymous_tools():
    original_name = "vendor___read_value"
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False)
    north = FastMCP("North")
    south = FastMCP("South")

    @north.tool(name=original_name, annotations=annotations)
    def read_north() -> dict[str, str]:
        return {"source": "north"}

    @south.tool(name=original_name, annotations=annotations)
    def read_south() -> dict[str, str]:
        return {"source": "south"}

    servers = {"source-one": north, "source-two": south}
    manifest = Manifest.model_validate(
        {
            "version": 1,
            "upstreams": [
                {
                    "id": source_id,
                    "namespace": namespace,
                    "url": f"http://{source_id}:8000/mcp",
                    "allowed_tools": [{"name": original_name}],
                }
                for source_id, namespace in [("source-one", "north"), ("source-two", "south")]
            ],
        }
    )
    metrics = Metrics()
    catalog = CatalogProvider(
        manifest, metrics, client_factory=lambda source: Client(servers[source.id])
    )
    async with Client(build_server("code", catalog, metrics)) as client:
        result = await client.call_tool(
            "execute",
            {
                "code": """
north = await call_tool('north___vendor___read_value', {})
south = await call_tool('south___vendor___read_value', {})
return {'sources': [north['source'], south['source']]}
"""
            },
        )
    assert result.data == {"sources": ["north", "south"]}


async def test_detected_contract_drift_revokes_previously_resolved_tool(demos, gateway):
    catalog, _metrics = gateway
    await catalog.refresh()
    resolved = await catalog.get_tool("inventory___get_asset")
    assert resolved is not None
    assert catalog.ready

    def get_asset(asset_id: str) -> str:
        return asset_id

    demos["inventory"].tool(get_asset)
    await catalog.refresh()
    assert not catalog.ready
    assert await catalog.get_tool("inventory___get_asset") is None
    assert await catalog.get_tool("support___get_ticket") is not None
    with pytest.raises(ToolError, match="no longer approved"):
        await resolved.run({"asset_id": "asset-001"})


async def test_http_readiness_and_host_origin(gateway):
    catalog, metrics = gateway
    app = build_app(Settings(), catalog, metrics)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost") as client:
        assert (await client.get("/health/live")).status_code == 200
        assert (await client.get("/health/ready")).status_code == 503
        response = await client.post("/mcp", json={})
        assert response.status_code == 503
        assert response.headers["retry-after"] == "30"

        async with app.lifespan(app):
            assert (await client.get("/health/ready")).status_code == 200
            assert "codemode_catalog_tools 2.0" in (await client.get("/metrics")).text
            headers = {"accept": "application/json, text/event-stream"}
            message = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/list",
                "params": {},
            }
            allowed = await client.post("/mcp", json=message, headers=headers)
            assert allowed.status_code == 200
            assert "get_schema" in allowed.text
            denied_host = await client.post(
                "/mcp", json=message, headers=headers | {"host": "fixture.example"}
            )
            denied_origin = await client.post(
                "/mcp", json=message, headers=headers | {"origin": "https://fixture.example"}
            )
            assert denied_host.status_code in {403, 421}
            assert denied_origin.status_code == 403
    assert not catalog.ready


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("url", "file:///tmp/demo"),
        ("url", "http://user@localhost/mcp"),
        ("url", "http://localhost/mcp?value=1"),
        ("url", "http://localhost/mcp#fragment"),
        ("namespace", "has_underscore"),
        ("allowed_tools", []),
    ],
)
def test_manifest_refuses_invalid_upstream(field, value):
    raw = load_manifest(DEMO_MANIFEST).model_dump(mode="json")
    raw["upstreams"][0][field] = value
    with pytest.raises(ValidationError):
        Manifest.model_validate(raw)


def test_manifest_rejects_duplicate_namespaces_and_tools():
    raw = load_manifest(DEMO_MANIFEST).model_dump(mode="json")
    raw["upstreams"][1]["namespace"] = raw["upstreams"][0]["namespace"]
    with pytest.raises(ValidationError, match="unique"):
        Manifest.model_validate(raw)

    raw = load_manifest(DEMO_MANIFEST).model_dump(mode="json")
    raw["upstreams"][0]["allowed_tools"] *= 2
    with pytest.raises(ValidationError, match="unique"):
        Manifest.model_validate(raw)


async def test_exact_name_selects_demo_tool_using_current_schema(demos):
    manifest = load_manifest(DEMO_MANIFEST)
    async with Client(demos["inventory"]) as client:
        (tool,) = await client.list_tools()
    (selector,) = manifest.upstreams[0].allowed_tools
    assert selector.matches(tool.name)
    assert not selector.matches(f"{tool.name}_write")
