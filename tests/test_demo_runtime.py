import ssl
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from fastmcp import Client
from fastmcp.exceptions import ToolError

from code_mode_gateway import demo, demo_personal, demo_setup, demo_source
from code_mode_gateway.catalog.config import Upstream
from code_mode_gateway.catalog.selection import discover_tools, validated_readonly_tools


def test_demo_certificates_have_distinct_trust_and_private_mounts(tmp_path, monkeypatch):
    server, client = tmp_path / "server", tmp_path / "client"
    upstream_server, upstream_client = tmp_path / "upstream-server", tmp_path / "upstream-client"
    locations = {
        "/demo-server-tls": server,
        "/demo-client-tls": client,
        "/demo-upstream-server-tls": upstream_server,
        "/demo-upstream-client-tls": upstream_client,
    }
    for location in locations.values():
        location.mkdir()
    monkeypatch.setattr(demo_setup, "Path", locations.__getitem__)
    demo_setup.main()
    authorities = []
    for served, caller, hostname in (
        (server, client, "mcp-trusted"),
        (upstream_server, upstream_client, "secure-inventory"),
    ):
        assert {file.name for file in served.iterdir()} == {
            "server.key",
            "server.pem",
            "client-ca.pem",
        }
        assert {file.name for file in caller.iterdir()} == {
            "client.key",
            "client.pem",
            "server-ca.pem",
        }
        assert (caller / "client.key").stat().st_mode & 0o777 == 0o640
        server_ca = x509.load_pem_x509_certificate((caller / "server-ca.pem").read_bytes())
        client_ca = x509.load_pem_x509_certificate((served / "client-ca.pem").read_bytes())
        server_cert = x509.load_pem_x509_certificate((served / "server.pem").read_bytes())
        client_cert = x509.load_pem_x509_certificate((caller / "client.pem").read_bytes())
        server_cert.verify_directly_issued_by(server_ca)
        client_cert.verify_directly_issued_by(client_ca)
        dns = server_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        assert dns.value.get_values_for_type(x509.DNSName) == [hostname]
        authorities.extend((server_ca.subject, client_ca.subject))
        verify = ssl.create_default_context(cafile=str(caller / "server-ca.pem"))
        verify.load_cert_chain(caller / "client.pem", caller / "client.key")
    assert len(set(authorities)) == 4
    trusted_client = x509.load_pem_x509_certificate((client / "client.pem").read_bytes())
    inventory_client_ca = x509.load_pem_x509_certificate(
        (upstream_server / "client-ca.pem").read_bytes()
    )
    with pytest.raises(ValueError, match="subject does not match"):
        trusted_client.verify_directly_issued_by(inventory_client_ca)

    demo_setup.main()
    assert (client / "client.pem").read_bytes() == trusted_client.public_bytes(
        serialization.Encoding.PEM
    )
    demo_setup.main(rotate=True)
    assert (client / "client.pem").read_bytes() != trusted_client.public_bytes(
        serialization.Encoding.PEM
    )


@pytest.mark.parametrize("mtls", [False, True])
def test_inventory_command_enforces_client_tls_on_the_private_listener(monkeypatch, mtls):
    argv = ["demo", "inventory"]
    if mtls:
        argv.append("--mtls")
    run = Mock()
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(demo.uvicorn, "run", run)
    demo.main()
    options = run.call_args.kwargs
    if mtls:
        assert options["port"] == 8443
        assert options["ssl_cert_reqs"] == ssl.CERT_REQUIRED
        assert options["ssl_certfile"] == "/demo-upstream-server-tls/server.pem"
        assert options["ssl_keyfile"] == "/demo-upstream-server-tls/server.key"
        assert options["ssl_ca_certs"] == "/demo-upstream-server-tls/client-ca.pem"
    else:
        assert options["port"] == 8080
        assert "ssl_cert_reqs" not in options


async def test_tool_filter_demo_classifies_real_fastmcp_metadata():
    source = Upstream.model_validate(
        {
            "id": "tool-filter-demo",
            "namespace": "tool-filter-demo",
            "url": "http://tool-filter-demo:8080/mcp",
            "allowed_tools": [{"name": "get_asset"}],
        }
    )
    async with Client(demo.build_demo("tool-filter")) as client:
        remote = tuple(await client.list_tools())

    assert {tool.name for tool in remote} == {"get_asset", "get_ticket", "list_asset_kinds"}
    assert all(tool.description for tool in remote)
    assert all(tool.input_schema.get("type") == "object" for tool in remote)
    assert all(
        tool.annotations is not None
        and tool.annotations.read_only_hint is True
        and tool.annotations.destructive_hint is False
        for tool in remote
    )

    discovered = {tool.name: tool for tool in discover_tools(source, remote)}
    available = "tool-filter-demo___get_asset"
    excluded = {
        "tool-filter-demo___get_ticket",
        "tool-filter-demo___list_asset_kinds",
    }
    assert set(discovered) == {available, *excluded}
    assert discovered[available].status == "available"
    assert discovered[available].exclusion_reasons == ()
    assert all(discovered[name].status == "excluded" for name in excluded)
    assert all(discovered[name].exclusion_reasons == ("not_allowlisted",) for name in excluded)
    assert all(discovered[name].input_schema is not None for name in excluded)

    validated = validated_readonly_tools(source, remote)
    assert [tool.name for tool in validated] == [available]
    assert validated[0].tool.name == "get_asset"


async def test_demo_personal_tools_use_only_the_verified_account(monkeypatch):
    verifier = demo_personal.FixtureVerifier("github")
    assert await verifier.verify_token("unknown") is None
    token = await verifier.verify_token("demo-github-bob")
    assert token is not None
    monkeypatch.setattr(demo_personal, "get_access_token", lambda: token)
    assert demo_personal.get_ticket("TEST")["summary"] == "Ticket for bob"
    assert demo_personal.get_repository("demo") == {"repository": "demo", "owner": "bob"}
    assert demo_personal.get_account() == {"owner": "bob"}
    monkeypatch.setattr(demo_personal, "get_access_token", lambda: None)
    with pytest.raises(ToolError):
        demo_personal.get_ticket("TEST")
    for domain in ("jira", "github"):
        server = demo_personal.build_demo(domain)
        assert server.name == domain
    command = Mock()
    monkeypatch.setattr(sys, "argv", ["demo", "bitbucket"])
    monkeypatch.setattr(demo_personal.uvicorn, "run", command)
    demo_personal.main()
    assert command.call_args.kwargs["port"] == 8080


async def test_demo_personal_middleware_preserves_non_http_scopes():
    """Keep non-HTTP scopes intact and select API-key middleware only when required."""
    downstream = AsyncMock()
    receive = AsyncMock()
    send = AsyncMock()
    scope = {"type": "websocket", "headers": [(b"authorization", b"Bearer fixture")]}

    await demo_personal.FixtureApiKey(downstream)(scope, receive, send)

    downstream.assert_awaited_once_with(scope, receive, send)
    github_middleware = demo_personal.FixtureVerifier("github").get_middleware()
    bitbucket_middleware = demo_personal.FixtureVerifier("bitbucket").get_middleware()
    assert len(bitbucket_middleware) == len(github_middleware) + 1
    assert bitbucket_middleware[0].cls is demo_personal.FixtureApiKey


async def test_jira_fixture_serves_oauth_metadata_tokens_and_health():
    """Exercise valid and invalid OAuth client-credential requests without network I/O."""
    app = demo_personal.build_demo("jira").http_app(stateless_http=True)
    async with (
        app.lifespan(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://fixture"
        ) as client,
    ):
        discovery = await client.get("/.well-known/openid-configuration")
        health = await client.get("/health/live")
        invalid_scheme = await client.post(
            "/token",
            headers={"Authorization": "Bearer invalid"},
            data={"grant_type": "client_credentials"},
        )
        invalid_encoding = await client.post(
            "/token",
            headers={"Authorization": "Basic %%%"},
            data={"grant_type": "client_credentials"},
        )
        invalid_secret = await client.post(
            "/token",
            auth=("demo-client-alice", "wrong"),
            data={"grant_type": "client_credentials"},
        )
        token = await client.post(
            "/token",
            auth=("demo-client-alice", "demo-client-secret-alice"),
            data={"grant_type": "client_credentials"},
        )

    assert discovery.json() == {
        "issuer": "http://jira:8080",
        "token_endpoint": "http://jira:8080/token",
    }
    assert health.json() == {"status": "live"}
    for response in (invalid_scheme, invalid_encoding, invalid_secret):
        assert response.status_code == 401
        assert response.json() == {"error": "invalid_client"}
    assert token.json() == {
        "access_token": "demo-jira-alice",
        "token_type": "Bearer",
        "expires_in": 60,
    }


async def test_bitbucket_fixture_accepts_only_the_custom_api_key_header():
    app = demo_personal.build_demo("bitbucket").http_app(stateless_http=True)
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "get_repository", "arguments": {"repository": "demo"}},
    }
    accept = ("Accept", "application/json, text/event-stream")
    key = ("X-API-Key", "demo-bitbucket-alice")
    bearer = ("Authorization", "Bearer demo-bitbucket-alice")
    async with (
        app.lifespan(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://fixture"
        ) as client,
    ):
        for headers in ([accept], [accept, bearer], [accept, key, key], [accept, key, bearer]):
            response = await client.post("/mcp", headers=headers, json=payload)
            assert response.status_code == 401
        response = await client.post("/mcp", headers=[accept, key], json=payload)
        assert response.status_code == 200
        assert '"owner":"alice"' in response.text


async def test_source_forwards_only_its_authenticated_header(monkeypatch):
    original = httpx2.AsyncClient
    response = httpx2.Response(200, headers={"content-type": "application/json"}, json={"ok": True})
    received = []

    def handle(request):
        received.append(request)
        return response

    def upstream(**kwargs):
        kwargs.pop("verify")
        return original(transport=httpx2.MockTransport(handle), **kwargs)

    app = demo_source.build_app(ssl.create_default_context())
    monkeypatch.setattr(demo_source, "AsyncClient", upstream)
    async with original(
        transport=httpx2.ASGITransport(app=app), base_url="http://source"
    ) as client:
        for invalid in ("", "Basic %%%", "Basic YWxpY2U6dmFsaWQ="):
            rejected = await client.post("/mcp", headers={"Authorization": invalid})
            assert rejected.status_code == 401
        allowed = await client.post(
            "/mcp",
            auth=("alice", "demo-alice"),
            headers={"X-CodeMode-Subject": "bob", "X-Other": "n/a"},
            json={"test": True},
        )
    assert allowed.json() == {"ok": True}
    assert len(received) == 1
    request = received[0]
    assert request.headers[demo_source.HEADER] == demo_source.DEMO_IDENTITIES["alice"]
    assert "authorization" not in request.headers
    assert "x-other" not in request.headers

    def offline(**_options):
        raise httpx2.ConnectError("fixture")

    monkeypatch.setattr(demo_source, "AsyncClient", offline)
    async with original(
        transport=httpx2.ASGITransport(app=app), base_url="http://source"
    ) as client:
        rejected = await client.post("/mcp", auth=("alice", "demo-alice"))
    assert rejected.status_code == 502


def test_source_command_loads_only_client_certs(monkeypatch):
    load = Mock()
    run = Mock()
    monkeypatch.setattr(demo_source.ssl, "create_default_context", load)
    monkeypatch.setattr(demo_source.uvicorn, "run", run)
    demo_source.main()
    assert load.call_args.kwargs["cafile"] == "/demo-client-tls/server-ca.pem"
    load.return_value.load_cert_chain.assert_called_once_with(
        Path("/demo-client-tls/client.pem"), Path("/demo-client-tls/client.key")
    )
    assert run.call_args.kwargs["port"] == 8080
