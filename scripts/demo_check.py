"""Verify the running Docker demo with two browser sessions and both MCP entries."""

import asyncio
import json
import os
import shutil
import subprocess
from collections.abc import AsyncGenerator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urljoin
from uuid import UUID, uuid4

from fastmcp import Client
from fastmcp.exceptions import ToolError
from httpx2 import AsyncClient, Response

WEB = "http://localhost:8080"
MCP = "http://localhost:8081/mcp"
ACCEPT = "application/json, text/event-stream"
BOB = "87926e43-54e6-41f5-8403-011fe94dfcc2"
ALICE = "87926e43-54e6-41f5-8403-011fe94dfcc1"
SHARED_CODE = """
bitbucket = await call_tool("bitbucket___get_repository", {"repository": "demo"})
inventory = await call_tool("inventory___get_asset", {"asset_id": "asset-001"})
secure_inventory = await call_tool("secure-inventory___get_asset", {"asset_id": "asset-001"})
"""
SHARED_TOOLS = (
    ("bitbucket", "bitbucket___get_repository", {"repository": "demo"}, "repository"),
    ("inventory", "inventory___get_asset", {"asset_id": "asset-001"}, "asset"),
    ("secure-inventory", "secure-inventory___get_asset", {"asset_id": "asset-001"}, "asset"),
)
CODE = (
    SHARED_CODE
    + """
jira = await call_tool("jira___get_ticket", {"ticket_id": "DEMO-1"})
linked = await call_tool("jira___get_ticket", {"ticket_id": inventory["ticket_id"]})
github = await call_tool("github___get_repository", {"repository": "demo"})
account = await call_tool("github___get_account", {})
return {
    "summary": jira["summary"], "bitbucket_owner": bitbucket["owner"],
    "owner": github["owner"], "account": account["owner"], "ticket": linked["ticket_id"],
}
"""
)


class Forms(HTMLParser):
    """Collect form actions and input values from an HTML document."""

    def __init__(self, source: str) -> None:
        """Parse the supplied HTML source immediately."""
        super().__init__()
        self.active: tuple[str, str, dict[str, str]] | None = None
        self.forms: list[tuple[str, str, dict[str, str]]] = []
        self.feed(source)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Start a form or record an input belonging to the active form."""
        nodes = dict(attrs)
        if tag == "form" and (action := nodes.get("action")):
            self.active = (nodes.get("id") or "", action, {})
        if tag == "input" and self.active and (name := nodes.get("name")):
            self.active[2][name] = nodes.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        """Store the active form when its closing tag is reached."""
        if tag == "form" and self.active:
            self.forms.append(self.active)
            self.active = None


async def keycloak(browser: AsyncClient, response: Response, user: str) -> Response:
    """Complete the demo Keycloak login flow for one fixture user."""
    for _step in range(5):
        response.raise_for_status()
        if "/idp/" not in response.url.path:
            return response
        forms = Forms(response.text)
        login = next((form for form in forms.forms if "username" in form[2]), None)
        if not login:
            raise RuntimeError("The Keycloak login form was unavailable.")
        _, action, data = login
        data.update(username=user, password=f"demo-{user}")
        # Browsers treat the HTTP loopback origin as secure. CookieJar does not.
        for cookie in browser.cookies.jar:
            if cookie.domain == "localhost.local" and cookie.path.startswith("/idp/"):
                cookie.secure = False
        response = await browser.post(urljoin(str(response.url), action), data=data)
    raise RuntimeError("The Keycloak authentication did not complete.")


async def api_write(
    browser: AsyncClient,
    method: str,
    path: str,
    payload: Mapping[str, object] | None = None,
    /,
    *,
    expected: int = 204,
    **fields: object,
) -> Response:
    """Send a CSRF-authenticated portal API mutation and assert its status.

    Dynamic request data belongs in ``payload`` so its keys cannot collide with
    control arguments such as ``expected``. Static call sites may use named fields.
    """
    if payload is not None and fields:
        raise ValueError("API writes accept either a payload or named fields, not both.")
    session = (await browser.get("/api/v1/session")).raise_for_status().json()
    response = await browser.request(
        method,
        f"/api/v1{path}",
        json=payload if payload is not None else fields or None,
        headers={"Origin": WEB, "X-CSRF-Token": session["csrf_token"]},
    )
    assert response.status_code == expected, (method, path, response.status_code)
    return response


async def tool_catalog(browser: AsyncClient, connector: str, query: str = "") -> dict:
    """Fetch one connector's filtered tool catalog through the portal API."""
    response = await browser.get(f"/api/v1/connections/{connector}/tools", params={"q": query})
    return response.raise_for_status().json()


async def configure(browser: AsyncClient, user: str, cleanup: AsyncExitStack) -> str:
    """Log in a user, configure connectors, and return an MCP token."""
    login = await keycloak(browser, await browser.get("/auth/login"), user)
    assert login.url.path in {"/connexions", "/connections"}
    assert '<html lang="en">' in login.text
    session = (await browser.get("/api/v1/session")).raise_for_status().json()
    assert session["user"]["role"] == "user"
    assert session["csrf_token"]
    assert (await browser.get("/api/v1/admin/users")).status_code == 403
    no_csrf = await browser.post("/api/v1/mcp-tokens", json={"label": "Refused"})
    assert no_csrf.status_code == 403
    created = await api_write(
        browser, "POST", "/mcp-tokens", expected=201, label=f"Docker smoke {user}"
    )
    assert "no-store" in created.headers.get("cache-control", "")
    token = created.json()["token"]
    connections = (await browser.get("/api/v1/connections")).raise_for_status().json()["items"]
    initial_states = {connection["id"]: connection["enabled"] for connection in connections}
    for connector, tool, arguments, query in SHARED_TOOLS:
        path = f"/connections/{connector}/state"
        cleanup.push_async_callback(
            api_write, browser, "PUT", path, enabled=initial_states[connector]
        )
        await api_write(browser, "PUT", path, enabled=False)
        assert not (await tool_catalog(browser, connector))["items"]
        await check_tool_unavailable(token, tool, arguments, query)
        await api_write(browser, "PUT", path, enabled=True)
        catalog = await tool_catalog(browser, connector)
        discovered = next(item for item in catalog["items"] if item["name"] == tool)
        assert discovered["status"] == "available"
    async with Client(MCP, auth=token) as client:
        shared = await client.call_tool(
            "execute",
            {
                "code": SHARED_CODE
                + 'return {"owner": bitbucket["owner"], "ticket": inventory["ticket_id"], '
                '"secure_asset": secure_inventory["asset_id"]}'
            },
        )
        assert unwrap(shared.data) == {
            "owner": "admin",
            "ticket": "SUP-101",
            "secure_asset": "asset-001",
        }
    for connector in ("jira", "github"):
        await api_write(
            browser, "PUT", f"/connections/{connector}/token", token=f"demo-{connector}-{user}"
        )
        await api_write(browser, "PUT", f"/connections/{connector}/state", enabled=True)
    await check_personal_explorer(browser, token)
    listing = (await browser.get("/api/v1/mcp-tokens")).raise_for_status()
    assert token not in listing.text, "The portal displayed a previously issued token."
    return token


async def check_shared_account_isolation(
    alice: AsyncClient, token_alice: str, token_bob: str
) -> None:
    """Verify disabling a shared connector affects only the selected account."""
    tool = "inventory___get_asset"
    arguments = {"asset_id": "asset-001"}
    await api_write(alice, "PUT", "/connections/inventory/state", enabled=False)
    try:
        assert not (await tool_catalog(alice, "inventory"))["items"]
        await check_tool_unavailable(token_alice, tool, arguments, "asset")
        await asyncio.to_thread(check_private_tool_unavailable, tool, "asset")
        async with Client(MCP, auth=token_bob) as client:
            result = unwrap_mapping((await client.call_tool(tool, arguments)).data)
            assert result["asset_id"] == "asset-001"
    finally:
        await api_write(alice, "PUT", "/connections/inventory/state", enabled=True)


async def check_personal_explorer(browser: AsyncClient, token: str) -> None:
    """Verify available and excluded personal tools share one safe catalog."""
    catalog = await tool_catalog(browser, "jira")
    assert catalog["total"] == 2
    assert catalog["available_total"] == 1
    assert catalog["excluded_total"] == 1
    jira_tools = {item["name"]: item for item in catalog["items"]}
    assert set(jira_tools) == {"jira___get_ticket", "jira___get_account"}

    ticket = jira_tools["jira___get_ticket"]
    assert ticket["status"] == "available"
    schema = json.loads(ticket["input_schema"]["text"])
    assert "ticket_id" in schema["properties"]

    account = jira_tools["jira___get_account"]
    assert account["status"] == "excluded"
    assert account["exclusion_reasons"] == ["not_allowlisted"]
    assert json.loads(account["input_schema"]["text"])["type"] == "object"

    filtered = await tool_catalog(browser, "jira", "account")
    assert filtered["available_total"] == 0
    assert filtered["excluded_total"] == 1
    assert [item["name"] for item in filtered["items"]] == ["jira___get_account"]
    async with Client(MCP, auth=token) as client:
        search = await client.call_tool("search", {"query": "ticket"})
        assert "jira___get_ticket" in repr(search)
    await check_tool_unavailable(token, "jira___get_account", {}, "account")
    await api_write(browser, "PUT", "/connections/jira/state", enabled=False)
    try:
        assert not (await tool_catalog(browser, "jira"))["items"]
        await check_tool_unavailable(token, "jira___get_ticket", {"ticket_id": "DEMO-1"}, "ticket")
    finally:
        await api_write(browser, "PUT", "/connections/jira/state", enabled=True)


async def check_tool_unavailable(
    token: str, tool: str, arguments: dict[str, str], query: str
) -> None:
    """Verify an unavailable tool cannot be discovered, inspected, or invoked."""
    async with Client(MCP, auth=token) as client:
        search = await client.call_tool("search", {"query": query, "detail": "full"})
        results = json.loads(search.content[0].text)
        assert tool not in {result["name"] for result in results}
        schema = await client.call_tool("get_schema", {"tools": [tool]})
        assert "Tools not found" in repr(schema)
        code = f"return await call_tool({tool!r}, {arguments!r})"
        for name, params in ((tool, arguments), ("execute", {"code": code})):
            try:
                await client.call_tool(name, params)
            except ToolError:
                continue
            raise RuntimeError(f"An unavailable tool was accepted via {name}.")


def unwrap(value: object) -> object:
    """Unwrap the compatibility result envelope returned by some clients."""
    return value["result"] if isinstance(value, dict) and set(value) == {"result"} else value


def unwrap_mapping(value: object) -> Mapping[str, object]:
    """Return an unwrapped MCP result after validating its mapping shape."""
    result = unwrap(value)
    if not isinstance(result, Mapping):
        raise TypeError("The MCP result was not a mapping.")
    return result


async def workflow(token: str, user: str) -> None:
    """Run the end-to-end Code Mode workflow for one authenticated user."""
    async with Client(MCP, auth=token) as client:
        assert {tool.name for tool in await client.list_tools()} == {
            "search",
            "get_schema",
            "execute",
        }
        result = await client.call_tool("execute", {"code": CODE})
        assert unwrap(result.data) == {
            "owner": user,
            "account": user,
            "bitbucket_owner": "admin",
            "summary": f"Ticket for {user}",
            "ticket": "SUP-101",
        }
        ticket = await client.call_tool("jira___get_ticket", {"ticket_id": "OTHER-1"})
        assert unwrap(ticket.data) == {
            "ticket_id": "OTHER-1",
            "status": "open",
            "summary": f"Ticket for {user}",
        }


def docker(*command: str, input_text: str | None = None) -> str:
    """Run a bounded Docker command and return captured standard output."""
    result = subprocess.run(
        ["docker", *command],
        input=input_text,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return result.stdout


def check_outbound_mtls() -> None:
    """Verify the secure upstream rejects clients without its certificate."""
    docker(
        "compose",
        "exec",
        "-T",
        "mcp",
        "python",
        "-",
        input_text="""
import ssl
import httpx2

base = "/demo-upstream-client-tls"
url = "https://secure-inventory:8443/health/live"
context = ssl.create_default_context(cafile=f"{base}/server-ca.pem")
try:
    httpx2.get(url, verify=context, trust_env=False, timeout=5)
except httpx2.TransportError:
    pass
else:
    raise AssertionError("The upstream accepted a connection without a client certificate.")
context.load_cert_chain(f"{base}/client.pem", f"{base}/client.key")
httpx2.get(url, verify=context, trust_env=False, timeout=5).raise_for_status()
""",
    )


def check_private_port() -> None:
    """Verify trusted-header MCP traffic requires mTLS and source isolation."""
    rpc = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "execute", "arguments": {"code": CODE}},
    }
    source_probe = """
import ssl
import httpx2
import json
headers = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
url = "https://mcp-trusted:8443/mcp"
tls = ssl.create_default_context(cafile="/demo-client-tls/server-ca.pem")
try:
    httpx2.post(url, json=RPC, headers={**headers, "X-CodeMode-Subject": ALICE}, verify=tls)
except httpx2.TransportError:
    pass
else:
    raise AssertionError("TLS accepted a connection without client cert")
tls.load_cert_chain("/demo-client-tls/client.pem", "/demo-client-tls/client.key")
with httpx2.Client(verify=tls, timeout=8) as client:
    assert client.post(url, json=RPC, headers=headers).status_code == 401
    unknown = {**headers, "X-CodeMode-Subject": "unknown"}
    assert client.post(url, json=RPC, headers=unknown).status_code in {401, 403}
    repeated = [("X-CodeMode-Subject", ALICE), ("X-CodeMode-Subject", BOB), *headers.items()]
    assert client.post(url, json=RPC, headers=repeated).status_code in {400, 401}
result = httpx2.post(
    "http://127.0.0.1:8080/mcp", json=RPC, headers={**headers, "X-CodeMode-Subject": BOB},
    auth=("alice", "demo-alice"), timeout=15,
)
result.raise_for_status()
assert "Ticket for alice" in result.text
assert "Ticket for bob" not in result.text
"""
    docker(
        "compose",
        "exec",
        "-T",
        "demo-source",
        "python",
        "-",
        input_text=f"RPC = {rpc!r}\nALICE = {ALICE!r}\nBOB = {BOB!r}\n{source_probe}",
    )
    docker(
        "compose",
        "exec",
        "-T",
        "portal",
        "python",
        "-",
        input_text=(
            "import socket\ntry:\n socket.create_connection(('mcp-trusted', 8443), 2)\n"
            "except OSError:\n pass\nelse:\n raise RuntimeError('Portal can reach private MCP')\n"
        ),
    )


def check_private_tool_unavailable(
    tool: str = "jira___get_ticket", query: str = "ticket", *, account: str = "alice"
) -> None:
    """Verify an unavailable tool is hidden on the trusted private gateway."""
    docker(
        "compose",
        "exec",
        "-T",
        "demo-source",
        "python",
        "-",
        input_text=f"TOOL = {tool!r}\nQUERY = {query!r}\nACCOUNT = {account!r}\n"
        """
import json

import httpx2

response = httpx2.post(
    "http://127.0.0.1:8080/mcp",
    auth=(ACCOUNT, f"demo-{ACCOUNT}"),
    headers={"accept": "application/json, text/event-stream"},
    json={
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "search", "arguments": {"query": QUERY, "detail": "full"}},
    },
    timeout=15,
)
response.raise_for_status()
if "text/event-stream" in response.headers["content-type"]:
    payload = next(line[6:] for line in response.text.splitlines() if line.startswith("data: "))
    result = json.loads(payload)["result"]
else:
    result = response.json()["result"]
tools = json.loads(result["content"][0]["text"])
assert TOOL not in {tool["name"] for tool in tools}
""",
    )


async def connector_revision(browser: AsyncClient, connector: str) -> dict:
    """Return the current administrator view of one connector revision."""
    response = (await browser.get("/api/v1/admin/connectors")).raise_for_status()
    return next(row for row in response.json()["items"] if row["id"] == connector)


async def check_live_catalog(admin: AsyncClient, token: str) -> None:
    """Verify catalog availability changes propagate without restarting gateways."""
    jira = await connector_revision(admin, "jira")
    editable = {key: jira[key] for key in ("label", "description", "tags", "allowed_tools")}
    await api_write(
        admin,
        "PUT",
        "/admin/connectors/jira",
        expected=200,
        expected_revision=jira["revision"],
        enabled=False,
        **editable,
    )
    try:
        await check_tool_unavailable(token, "jira___get_ticket", {"ticket_id": "DEMO-1"}, "ticket")
        await asyncio.to_thread(check_private_tool_unavailable)
    finally:
        disabled = await connector_revision(admin, "jira")
        await api_write(
            admin,
            "PUT",
            "/admin/connectors/jira",
            expected=200,
            expected_revision=disabled["revision"],
            enabled=True,
            **editable,
        )
    await workflow(token, "alice")


async def check_connector_deletion(admin: AsyncClient, alice: AsyncClient, token: str) -> None:
    """Verify permanent connector deletion removes access but reserves identifiers."""
    connector = f"smoke-{uuid4().hex[:12]}"
    tool = f"{connector}___get_ticket"
    editable = {
        "label": "Disposable smoke connector",
        "description": "",
        "tags": [],
        "allowed_tools": [{"name": "get_ticket"}],
    }
    created = await api_write(
        admin,
        "POST",
        "/admin/connectors",
        expected=201,
        connector_id=connector,
        namespace=connector,
        endpoint="http://jira:8080/mcp",
        **editable,
    )
    revision = created.json()["revision"]
    try:
        updated = await api_write(
            admin,
            "PUT",
            f"/admin/connectors/{connector}",
            expected=200,
            expected_revision=revision,
            enabled=True,
            **editable,
        )
        revision = updated.json()["revision"]
        fixture = "demo-jira-alice"
        await api_write(alice, "PUT", f"/connections/{connector}/token", token=fixture)
        await api_write(alice, "PUT", f"/connections/{connector}/state", enabled=True)
        async with Client(MCP, auth=token) as client:
            ticket = await client.call_tool(tool, {"ticket_id": "DEMO-1"})
            assert unwrap_mapping(ticket.data)["summary"] == "Ticket for alice"
    finally:
        await api_write(
            admin, "DELETE", f"/admin/connectors/{connector}?expected_revision={revision}"
        )
    await check_tool_unavailable(token, tool, {"ticket_id": "DEMO-1"}, connector)
    remaining = (await admin.get("/api/v1/admin/connectors")).raise_for_status().json()["items"]
    assert all(item["id"] != connector for item in remaining)
    reserved = await api_write(
        admin,
        "POST",
        "/admin/connectors",
        expected=409,
        connector_id=connector,
        namespace=connector,
        profile_id="jira",
        **editable,
    )
    assert "ID or tool namespace is reserved" in reserved.json()["detail"]


async def check_custom_endpoint(admin: AsyncClient, alice: AsyncClient, token: str) -> None:
    """Verify custom endpoint allowlists, activation, and tool invocation."""
    connector = f"custom-{uuid4().hex[:12]}"
    endpoint = "http://inventory-custom:8080/mcp"
    fields = {
        "label": "Custom demo inventory",
        "allowed_tools": [{"name": "get_asset"}],
        "icon": "terminal",
    }
    denied = await api_write(
        admin,
        "POST",
        "/admin/connectors",
        expected=422,
        connector_id=connector,
        namespace=connector,
        endpoint="https://unapproved.invalid/mcp",
        **fields,
    )
    assert denied.json()["code"] == "endpoint_origin_not_approved"
    portal_url = await api_write(
        admin,
        "POST",
        "/admin/connectors",
        expected=422,
        connector_id=connector,
        namespace=connector,
        endpoint="https://localhost:8080",
        **fields,
    )
    assert portal_url.json()["code"] == "portal_url_is_not_mcp"
    created = (
        await api_write(
            admin,
            "POST",
            "/admin/connectors",
            expected=201,
            connector_id=connector,
            namespace=connector,
            endpoint=endpoint,
            **fields,
        )
    ).json()
    revision = created["revision"]
    try:
        assert created["endpoint"] == endpoint
        assert created["icon"] == "terminal"
        probe = await api_write(admin, "POST", f"/admin/connectors/{connector}/test", expected=200)
        assert probe.json()["status"] == "ready"
        updated = await api_write(
            admin,
            "PUT",
            f"/admin/connectors/{connector}",
            expected=200,
            expected_revision=revision,
            enabled=True,
            **fields,
        )
        revision = updated.json()["revision"]
        connections = (await alice.get("/api/v1/connections")).raise_for_status().json()["items"]
        view = next(connection for connection in connections if connection["id"] == connector)
        assert view["icon"] == "terminal"
        assert view["credential_mode"] == "anonymous"
        await api_write(alice, "PUT", f"/connections/{connector}/state", enabled=True)
        tool = f"{connector}___get_asset"
        async with Client(MCP, auth=token) as client:
            result = await client.call_tool(tool, {"asset_id": "asset-001"})
            assert unwrap_mapping(result.data)["asset_id"] == "asset-001"
    finally:
        await api_write(
            admin, "DELETE", f"/admin/connectors/{connector}?expected_revision={revision}"
        )


async def check_full_connector_edit(admin: AsyncClient, alice: AsyncClient, token: str) -> None:
    """Verify a complete connector identity edit resets and restores access safely."""
    connector = f"edit-{uuid4().hex[:12]}"
    path = f"/admin/connectors/{connector}"
    settings = {
        "label": "Editable smoke connector",
        "allowed_tools": [{"name": "get_ticket"}],
    }
    created = await api_write(
        admin,
        "POST",
        "/admin/connectors",
        expected=201,
        connector_id=connector,
        namespace=connector,
        endpoint="http://jira:8080/mcp",
        authentication={"method": "bearer", "scope": "shared"},
        credentials={"token": "demo-jira-admin"},
        **settings,
    )
    revision = created.json()["revision"]
    try:
        enabled = await api_write(
            admin, "PUT", path, expected=200, expected_revision=revision, enabled=True, **settings
        )
        revision = enabled.json()["revision"]
        ticket_args = {"ticket_id": "SMOKE"}
        ticket = await call_managed_tool(alice, token, connector, "get_ticket", ticket_args)
        assert ticket["summary"] == "Ticket for admin"

        renamed_prefix = f"{connector}-tools"
        renamed = await api_write(
            admin,
            "PUT",
            path,
            expected=200,
            expected_revision=revision,
            enabled=True,
            namespace=renamed_prefix,
            **settings,
        )
        revision = renamed.json()["revision"]
        tool = f"{renamed_prefix}___get_ticket"
        catalog = await tool_catalog(alice, connector)
        assert any(
            item["name"] == tool and item["status"] == "available" for item in catalog["items"]
        )

        reconfigure = {
            "label": settings["label"],
            "expected_revision": revision,
            "enabled": True,
            "allowed_tools": [{"name": "get_asset"}],
            "connection": {
                "endpoint": "http://inventory-custom:8080/mcp",
                "use_deployment_profile": False,
            },
        }
        refused = await api_write(admin, "PUT", path, expected=409, **reconfigure)
        assert refused.json()["code"] == "catalog_access_reset_required"
        async with Client(MCP, auth=token) as client:
            result = await client.call_tool(tool, ticket_args)
            assert unwrap_mapping(result.data)["summary"] == "Ticket for admin"

        changed = await api_write(
            admin, "PUT", path, expected=200, reset_access=True, **reconfigure
        )
        revision = changed.json()["revision"]
        assert changed.json()["endpoint"] == reconfigure["connection"]["endpoint"]
        assert not (await tool_catalog(alice, connector))["items"]
        await check_tool_unavailable(token, tool, ticket_args, "ticket")
        await api_write(alice, "PUT", f"/connections/{connector}/state", enabled=True)
        new_tool = f"{renamed_prefix}___get_asset"
        async with Client(MCP, auth=token) as client:
            result = await client.call_tool(new_tool, {"asset_id": "asset-001"})
            assert unwrap_mapping(result.data)["asset_id"] == "asset-001"
    finally:
        await api_write(admin, "DELETE", f"{path}?expected_revision={revision}")


@asynccontextmanager
async def managed_connector(
    admin: AsyncClient,
    endpoint: str,
    authentication: dict[str, str],
    tool: str,
    *,
    credentials: dict[str, str] | None = None,
) -> AsyncGenerator[str]:
    """Create a temporary managed connector and delete it after validation."""
    connector = f"auth-{uuid4().hex[:12]}"
    fields = {
        "label": "Managed authentication smoke test",
        "allowed_tools": [{"name": tool}],
    }
    created = await api_write(
        admin,
        "POST",
        "/admin/connectors",
        expected=201,
        connector_id=connector,
        namespace=connector,
        endpoint=endpoint,
        authentication=authentication,
        **({"credentials": credentials} if credentials is not None else {}),
        **fields,
    )
    revision = created.json()["revision"]
    try:
        assert "credentials" not in created.json()
        probe = await api_write(admin, "POST", f"/admin/connectors/{connector}/test", expected=200)
        assert probe.json()["status"] == ("ready" if credentials else "personal")
        enabled = await api_write(
            admin,
            "PUT",
            f"/admin/connectors/{connector}",
            expected=200,
            expected_revision=revision,
            enabled=True,
            **fields,
        )
        revision = enabled.json()["revision"]
        yield connector
    finally:
        await api_write(
            admin, "DELETE", f"/admin/connectors/{connector}?expected_revision={revision}"
        )


def oauth_fixture(account: str) -> dict[str, str]:
    """Return deterministic OAuth client credentials for a demo account."""
    return {"client_id": f"demo-client-{account}", "client_secret": f"demo-client-secret-{account}"}


def uploaded_mtls_fixture() -> dict[str, str]:
    """Read the demo client certificate bundle as uploaded credential fields."""
    pem = docker(
        "compose",
        "exec",
        "-T",
        "portal",
        "python",
        "-",
        input_text="""
import json
from pathlib import Path
base = Path('/demo-upstream-client-tls')
print(json.dumps({
    field: (base / filename).read_text()
    for field, filename in {'certificate': 'client.pem', 'private_key': 'client.key',
                            'ca_certificate': 'server-ca.pem'}.items()
}))
""",
    )
    return json.loads(pem)


async def call_managed_tool(  # noqa: PLR0913 - exercise a single user, connector, and call
    portal: AsyncClient,
    token: str,
    connector: str,
    tool: str,
    arguments: dict[str, str],
    *,
    credentials: dict[str, str] | None = None,
) -> Mapping[str, object]:
    """Configure and invoke one tool exposed by a managed connector."""
    if credentials is not None:
        await api_write(
            portal,
            "PUT",
            f"/connections/{connector}/credentials",
            credentials,
        )
    assert not (await tool_catalog(portal, connector))["items"]
    await api_write(portal, "PUT", f"/connections/{connector}/state", enabled=True)
    public_tool = f"{connector}___{tool}"
    catalog = await tool_catalog(portal, connector)
    discovered = next(item for item in catalog["items"] if item["name"] == public_tool)
    assert discovered["status"] == "available"
    async with Client(MCP, auth=token) as client:
        return unwrap_mapping((await client.call_tool(public_tool, arguments)).data)


async def check_managed_authentication(
    admin: AsyncClient, alice: AsyncClient, bob: AsyncClient, token_alice: str, token_bob: str
) -> None:
    """Verify shared and personal OAuth plus personal mTLS authentication."""
    issuer = "http://jira:8080"
    async with managed_connector(
        admin,
        f"{issuer}/mcp",
        {
            "method": "oauth",
            "scope": "shared",
            "discovery_url": f"{issuer}/.well-known/openid-configuration",
        },
        "get_ticket",
        credentials=oauth_fixture("admin"),
    ) as shared:
        ticket = await call_managed_tool(
            alice, token_alice, shared, "get_ticket", {"ticket_id": "A"}
        )
        assert ticket["summary"] == "Ticket for admin"

    async with managed_connector(
        admin,
        f"{issuer}/mcp",
        {"method": "oauth", "scope": "personal", "token_url": f"{issuer}/token"},
        "get_ticket",
    ) as personal:
        for portal, token, account in ((alice, token_alice, "alice"), (bob, token_bob, "bob")):
            ticket = await call_managed_tool(
                portal,
                token,
                personal,
                "get_ticket",
                {"ticket_id": "A"},
                credentials=oauth_fixture(account),
            )
            assert ticket["summary"] == f"Ticket for {account}"

    async with managed_connector(
        admin,
        "https://secure-inventory:8443/mcp",
        {"method": "mtls", "scope": "personal"},
        "get_asset",
    ) as secure:
        asset = await call_managed_tool(
            alice,
            token_alice,
            secure,
            "get_asset",
            {"asset_id": "asset-001"},
            credentials=await asyncio.to_thread(uploaded_mtls_fixture),
        )
        assert asset["asset_id"] == "asset-001"


async def check_private_catalog(
    admin: AsyncClient,
    alice: AsyncClient,
    bob: AsyncClient,
    token_alice: str,
    token_bob: str,
) -> None:
    """Verify private connectors remain isolated to their owning accounts."""
    fields = {
        "label": "Private smoke inventory",
        "icon": "terminal",
        "allowed_tools": [{"name": "get_asset"}],
    }
    endpoint = "http://inventory-custom:8080/mcp"
    async with AsyncExitStack() as cleanup:
        records = []
        for owner in (alice, bob):
            created = await api_write(
                owner, "POST", "/private-connectors", expected=201, endpoint=endpoint, **fields
            )
            record = created.json()
            records.append(record)
            cleanup.push_async_callback(
                api_write,
                owner,
                "DELETE",
                f"/private-connectors/{record['id']}?expected_revision={record['revision']}",
            )
        private, other = records
        assert private["namespace"] != other["namespace"]
        connector = private["id"]
        path = f"/private-connectors/{connector}"
        assert (await alice.get(f"/api/v1{path}")).raise_for_status().json()["endpoint"] == endpoint
        assert (await bob.get(f"/api/v1{path}")).status_code == 404
        assert (await admin.get(f"/api/v1{path}")).status_code == 404
        await api_write(bob, "POST", f"{path}/test", expected=404)
        await api_write(admin, "POST", f"/admin/connectors/{connector}/test", expected=404)
        await api_write(
            bob, "DELETE", f"{path}?expected_revision={private['revision']}", expected=404
        )
        await api_write(bob, "PUT", f"/connections/{connector}/state", expected=422, enabled=True)
        probe = await api_write(alice, "POST", f"{path}/test", expected=200)
        assert probe.json()["status"] == "ready"
        await api_write(alice, "PUT", f"/connections/{connector}/state", enabled=True)
        tool = f"{private['namespace']}___get_asset"
        arguments = {"asset_id": "asset-001"}
        async with Client(MCP, auth=token_alice) as client:
            result = await client.call_tool(tool, arguments)
            assert unwrap_mapping(result.data)["asset_id"] == "asset-001"
        await check_tool_unavailable(token_bob, tool, arguments, "asset")
        await asyncio.to_thread(check_private_tool_unavailable, tool, "asset", account="bob")
        metrics = (await alice.get("http://localhost:8081/metrics")).raise_for_status().text
        assert connector not in metrics
        for browser, listing in ((bob, "/connections"), (admin, "/admin/connectors")):
            items = (await browser.get(f"/api/v1{listing}")).raise_for_status().json()["items"]
            assert all(item["id"] != connector for item in items)

    await check_tool_unavailable(token_alice, tool, arguments, "asset")


async def check_roles(admin: AsyncClient, bob: AsyncClient) -> None:
    """Verify administrator role safeguards, promotion, and revocation."""
    session = (await admin.get("/api/v1/session")).raise_for_status().json()
    assert session["user"]["role"] == "admin"
    for section in ("audit", "trusted-identities"):
        assert (await admin.get(f"/api/v1/admin/{section}")).status_code == 404
    await api_write(admin, "DELETE", f"/admin/users/{session['user']['id']}", expected=409)
    await api_write(
        admin,
        "PATCH",
        f"/admin/users/{session['user']['id']}/role",
        expected=409,
        role="user",
    )
    await api_write(admin, "PATCH", f"/admin/users/{BOB}/role", role="admin")
    try:
        (await bob.get("/api/v1/admin/users")).raise_for_status()
        await keycloak(bob, await bob.get("/auth/login"), "bob")
        assert (await bob.get("/api/v1/session")).json()["user"]["role"] == "admin"
    finally:
        await api_write(admin, "PATCH", f"/admin/users/{BOB}/role", role="user")
    assert (await bob.get("/api/v1/admin/users")).status_code == 403


async def check_daily_usage(
    admin: AsyncClient, alice: AsyncClient, http: AsyncClient, token: str
) -> None:
    """Verify buffered calls reach personal and global daily usage reports."""
    usage_path = "/api/v1/usage"
    assert (await alice.get(usage_path, params={"scope": "global"})).status_code == 403
    self_query = {"scope": "self", "days": 7}
    await asyncio.to_thread(docker, "compose", "stop", "worker")
    try:
        before = (await alice.get(usage_path, params=self_query)).raise_for_status().json()
        async with Client(MCP, auth=token) as client:
            ticket = await client.call_tool("jira___get_ticket", {"ticket_id": "DEMO-1"})
            assert unwrap_mapping(ticket.data)["summary"] == "Ticket for alice"
        buffered = (await alice.get(usage_path, params=self_query)).raise_for_status().json()
        assert buffered["totals"]["calls"] == before["totals"]["calls"]
    finally:
        await asyncio.to_thread(docker, "compose", "start", "worker")
    async with asyncio.timeout(75):
        while True:
            personal = (await alice.get(usage_path, params=self_query)).raise_for_status().json()
            if personal["totals"]["calls"] > before["totals"]["calls"]:
                break
            await asyncio.sleep(2)
    global_ = (
        (await admin.get(usage_path, params={"scope": "global", "days": 7}))
        .raise_for_status()
        .json()
    )
    assert len(personal["series"]) == len(global_["series"]) == 7
    assert personal["updated_at"]
    assert global_["updated_at"]
    assert global_["totals"]["calls"] >= personal["totals"]["calls"] > 0
    if os.getenv("CODEMODE_SMOKE_PAUSE_REDIS") == "1":
        await check_usage_unavailable(http, token)


async def check_usage_unavailable(http: AsyncClient, token: str) -> None:
    """Verify MCP admission fails closed while Redis is unavailable and recovers."""
    headers = {"Accept": ACCEPT, "Authorization": f"Bearer {token}"}
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    await asyncio.to_thread(docker, "compose", "stop", "redis")
    try:
        assert (await http.get("http://localhost:8081/health/ready")).status_code == 200
        denied = await http.post(MCP, headers=headers, json=payload)
        assert denied.status_code == 502
    finally:
        await asyncio.to_thread(docker, "compose", "start", "redis")
    for _ in range(40):
        response = await http.post(MCP, headers=headers, json=payload)
        if response.status_code != 502:
            assert response.status_code == 200
            return
        await asyncio.sleep(0.5)
    raise AssertionError("MCP did not recover after Redis restarted.")


class FixtureModel(BaseHTTPRequestHandler):
    """Local chat model fixture that expects to receive the actual MCP result."""

    def log_message(self, *_args: object, **_kwargs: object) -> None:
        """Suppress HTTP fixture access logging."""
        return

    def do_POST(self) -> None:
        """Serve deterministic streaming chat completions and tool calls."""
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tool_messages = [
            item.get("content") for item in request["messages"] if item["role"] == "tool"
        ]
        if tool_messages:
            if "Ticket for alice" not in json.dumps(tool_messages):
                self.send_error(422, "Unexpected MCP result")
                return
            delta, finish = {"content": "CodeMode fixture completed."}, "stop"
        elif request.get("tools"):
            names = [item["function"]["name"] for item in request["tools"]]
            execute = next((name for name in names if name.endswith("codemode_execute")), None)
            if not execute:
                self.send_error(422, "CodeMode execute was not exposed")
                return
            delta = {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_fixture",
                        "type": "function",
                        "function": {"name": execute, "arguments": json.dumps({"code": CODE})},
                    }
                ]
            }
            finish = "tool_calls"
        else:
            delta, finish = {"content": "Fixture session"}, "stop"

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for choice in (
            {"delta": {"role": "assistant", **delta}, "finish_reason": None},
            {"delta": {}, "finish_reason": finish},
        ):
            payload = {
                "id": "chatcmpl-fixture",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "fixture",
                "choices": [{"index": 0, **choice}],
            }
            self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def check_opencode(token: str) -> None:
    """Run an optional OpenCode protocol and Code Mode integration check."""
    program = shutil.which("opencode")
    if not program:
        print("OpenCode is unavailable. The MCP protocol was tested with FastMCP Client.")
        return
    remote: dict[str, object] = {
        "type": "remote",
        "url": MCP,
        "oauth": False,
        "headers": {"Authorization": "Bearer {env:CODEMODE_MCP_TOKEN}"},
    }
    release = subprocess.run([program, "--version"], capture_output=True, text=True, check=True)
    config: dict[str, object]
    if release.stdout.strip().startswith("1."):
        config = {"mcp": {"codemode": remote}}
    else:
        config = {"mcp": {"servers": {"codemode": {**remote, "codemode": False}}}}

    with (
        ThreadingHTTPServer(("127.0.0.1", 0), FixtureModel) as server,
        TemporaryDirectory(prefix="codemode-opencode-") as directory,
    ):
        base_url = f"http://127.0.0.1:{server.server_port}/v1"
        config["provider"] = {
            "local-fixture": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Local fixture",
                "options": {"baseURL": base_url},
                "models": {"fixture": {"name": "Local fixture"}},
            }
        }
        environment = {
            **os.environ,
            "OPENCODE_CONFIG_CONTENT": json.dumps(config),
            "OPENCODE_DISABLE_AUTOUPDATE": "true",
            "CODEMODE_MCP_TOKEN": token,
            "XDG_DATA_HOME": directory,
            "XDG_CONFIG_HOME": directory,
            "XDG_CACHE_HOME": directory,
            "XDG_STATE_HOME": directory,
            "NO_COLOR": "1",
        }
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            result = subprocess.run(
                [program, "mcp", "list"],
                cwd=directory,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            assert "codemode" in result.stdout
            assert "connected" in result.stdout.lower()
            result = subprocess.run(
                [program, "run", "--pure", "--model", "local-fixture/fixture", "Read the fixture."],
                cwd=directory,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
                timeout=45,
            )
            assert "CodeMode fixture completed." in result.stdout, "OpenCode workflow failed."
        finally:
            server.shutdown()
            worker.join()


async def smoke() -> None:  # noqa: PLR0915 - orchestrate the complete end-to-end demo contract
    """Run the complete Docker demo smoke test and secret-leak checks."""
    async with (
        AsyncClient(base_url=WEB, follow_redirects=True, timeout=20) as alice,
        AsyncClient(base_url=WEB, follow_redirects=True, timeout=20) as bob,
        AsyncClient(base_url=WEB, follow_redirects=True, timeout=20) as admin,
        AsyncClient(timeout=10) as http,
        AsyncExitStack() as cleanup,
    ):
        for endpoint in (f"{WEB}/health/ready", "http://localhost:8081/health/ready"):
            (await http.get(endpoint)).raise_for_status()
        assert (await http.get(f"{WEB}/mcp")).status_code == 404
        assert (await http.get("http://localhost:8081/acces-mcp")).status_code == 404
        async with asyncio.TaskGroup() as setup:
            alice_setup = setup.create_task(configure(alice, "alice", cleanup))
            bob_setup = setup.create_task(configure(bob, "bob", cleanup))
        token_alice, token_bob = alice_setup.result(), bob_setup.result()
        await check_shared_account_isolation(alice, token_alice, token_bob)
        await asyncio.gather(workflow(token_alice, "alice"), workflow(token_bob, "bob"))
        await asyncio.to_thread(check_outbound_mtls)
        await asyncio.to_thread(check_private_port)
        await keycloak(admin, await admin.get("/auth/login"), "admin")
        await check_roles(admin, bob)
        await check_live_catalog(admin, token_alice)
        await check_custom_endpoint(admin, alice, token_alice)
        await check_full_connector_edit(admin, alice, token_alice)
        await check_managed_authentication(admin, alice, bob, token_alice, token_bob)
        await check_private_catalog(admin, alice, bob, token_alice, token_bob)
        await check_connector_deletion(admin, alice, token_alice)
        await asyncio.to_thread(check_opencode, token_alice)
        await check_daily_usage(admin, alice, http, token_alice)

        if os.getenv("CODEMODE_SMOKE_PAUSE_PORTAL") == "1":
            await asyncio.to_thread(docker, "compose", "stop", "portal")
            try:
                await workflow(token_alice, "alice")
            finally:
                await asyncio.to_thread(docker, "compose", "up", "-d", "--no-deps", "portal")
            for _ in range(20):
                if (await http.get(f"{WEB}/health/ready")).is_success:
                    break
                await asyncio.sleep(0.5)

        assert (await http.post(MCP, headers={"X-CodeMode-Subject": BOB})).status_code in {400, 401}
        token_id = UUID(hex=token_alice.removeprefix("cmg_").partition(".")[0])
        await api_write(alice, "DELETE", f"/mcp-tokens/{token_id}")
        assert (
            await http.post(MCP, headers={"Authorization": f"Bearer {token_alice}"})
        ).status_code == 401
        async with Client(MCP, auth=token_bob) as client:
            ticket = await client.call_tool("jira___get_ticket", {"ticket_id": "DEMO-1"})
            assert unwrap_mapping(ticket.data)["summary"] == "Ticket for bob"
        deleted_token = await check_account_deletion(admin)
        token_id = UUID(hex=token_bob.removeprefix("cmg_").partition(".")[0])
        await api_write(bob, "DELETE", f"/mcp-tokens/{token_id}")

    snapshot = docker(
        "compose", "exec", "-T", "postgres", "pg_dump", "-U", "postgres", "--data-only", "codemode"
    )
    logs = docker("compose", "logs", "--no-color", "portal", "mcp", "mcp-trusted")
    fixture_tokens = [
        f"demo-{connector}-{account}"
        for connector in ("jira", "bitbucket", "github")
        for account in ("alice", "bob")
    ]
    fixed_fixture = "demo-bitbucket-admin"
    oauth_secrets = [
        oauth_fixture(account)["client_secret"] for account in ("alice", "bob", "admin")
    ]
    for secret in (
        token_alice,
        token_bob,
        deleted_token,
        fixed_fixture,
        *fixture_tokens,
        *oauth_secrets,
        "-----BEGIN PRIVATE KEY-----",
    ):
        assert secret not in snapshot
        assert secret not in logs
    print("Verified per-account connector activation, OIDC, RBAC, workflows, mTLS and usage.")


def create_disposable_account() -> dict:
    """Create a short-lived principal, trusted mapping, and MCP token in Docker."""
    fixture = docker(
        "compose",
        "exec",
        "-T",
        "portal",
        "python",
        "-",
        input_text="""
import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from code_mode_gateway.persistence import Database
from code_mode_gateway.persistence.database import database_url_from_env

async def create():
    database = Database(database_url_from_env())
    try:
        async with database.transaction() as store:
            subject = f"smoke-{uuid4().hex}"
            user = await store.upsert_principal("https://smoke.invalid", subject)
            await store.upsert_trusted_mapping("demo-source", subject, user.id)
            _, token = await store.issue_mcp_token(
                user.id, "Disposable smoke token", datetime.now(UTC) + timedelta(minutes=5)
            )
        print(json.dumps({"id": str(user.id), "subject": subject, "token": token}))
    finally:
        await database.close()

asyncio.run(create())
""",
    )
    return json.loads(fixture)


def trusted_status(subject: str) -> int:
    """Return the trusted gateway status observed for an external subject."""
    status = docker(
        "compose",
        "exec",
        "-T",
        "demo-source",
        "python",
        "-",
        input_text=f"subject = {subject!r}\n"
        """
import ssl
import httpx2

tls = ssl.create_default_context(cafile="/demo-client-tls/server-ca.pem")
tls.load_cert_chain("/demo-client-tls/client.pem", "/demo-client-tls/client.key")
response = httpx2.post(
    "https://mcp-trusted:8443/mcp",
    headers={"accept": "application/json, text/event-stream", "X-CodeMode-Subject": subject},
    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    verify=tls,
    timeout=8,
)
print(response.status_code)
""",
    )
    return int(status)


async def check_account_deletion(admin: AsyncClient) -> str:
    """Verify account deletion revokes bearer and trusted identities."""
    fixture = await asyncio.to_thread(create_disposable_account)
    token = fixture["token"]
    try:
        async with Client(MCP, auth=token) as client:
            assert await client.list_tools()
        assert await asyncio.to_thread(trusted_status, fixture["subject"]) == 200
    finally:
        await api_write(admin, "DELETE", f"/admin/users/{fixture['id']}")
    response = await admin.post(MCP, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert await asyncio.to_thread(trusted_status, fixture["subject"]) == 401
    return token


if __name__ == "__main__":
    asyncio.run(smoke())
