import json
import ssl
from base64 import b64decode
from functools import partial
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs

import pytest
from httpx2 import AsyncByteStream, AsyncClient, MockTransport, Response

from code_mode_gateway.catalog.config import Upstream
from code_mode_gateway.catalog.web_auth import WebAuthPolicy
from code_mode_gateway.upstreams import managed_auth
from code_mode_gateway.upstreams.client import connect
from code_mode_gateway.upstreams.managed_auth import (
    ManagedAuthError,
    ManagedAuthResolver,
    PreparedCredentials,
)
from tests.test_gateway_tls import certificate_files, handshake

_ISSUER_ENDPOINT = "https://issuer.test/token"
_SAMPLE_ACCESS = "fixture-access"


class _Body(AsyncByteStream):
    def __init__(self, value):
        self.value = value

    async def __aiter__(self):
        yield self.value


def _reply(data, status=200, **headers):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    return Response(status, headers=headers, stream=_Body(body))


@pytest.fixture
def oauth_http(monkeypatch):
    def mount(handler):
        def client(**kwargs):
            assert kwargs["follow_redirects"] is False
            assert kwargs["trust_env"] is False
            return AsyncClient(transport=MockTransport(handler), **kwargs)

        monkeypatch.setattr(managed_auth, "AsyncClient", client)

    return mount


def _oauth_policy(**endpoint):
    return WebAuthPolicy(scope="personal", method="oauth", **endpoint)


def _source(policy, url="https://localhost/mcp"):
    return Upstream.model_validate(
        {
            "id": "inventory",
            "namespace": "inventory",
            "url": url,
            "allowed_tools": [{"name": "get_asset"}],
            "web_auth": policy,
        }
    )


async def test_managed_oauth_uses_correct_basic_auth_and_bound_token_cache(oauth_http, monkeypatch):
    calls = []

    def request(http_request):
        calls.append(http_request)
        return _reply({"token_type": "bearer", "access_token": _SAMPLE_ACCESS, "expires_in": 90})

    now = [100.0]
    monkeypatch.setattr(managed_auth, "monotonic", lambda: now[0])
    oauth_http(request)
    resolver = ManagedAuthResolver(("https://issuer.test",))
    policy = _oauth_policy(token_url=_ISSUER_ENDPOINT, oauth_scope="read tools")
    payload = {"client_id": "client:id", "client_secret": "client+ secret"}

    first = await resolver.prepare(policy, payload)
    assert first.token == _SAMPLE_ACCESS
    assert first.tls_context is None
    assert _SAMPLE_ACCESS not in repr(first)
    assert await resolver.prepare(policy, payload) is first
    assert len(calls) == 1
    assert str(calls[0].url) == _ISSUER_ENDPOINT
    encoded = calls[0].headers["authorization"].removeprefix("Basic ")
    assert b64decode(encoded) == b"client%3Aid:client%2B+secret"
    assert parse_qs(calls[0].content.decode()) == {
        "grant_type": ["client_credentials"],
        "scope": ["read tools"],
    }

    other = await resolver.prepare(policy, payload | {"client_secret": "another"})
    assert other is not first
    now[0] += 81
    assert await resolver.prepare(policy, payload) is not first
    assert len(calls) == 3


async def test_managed_oauth_discovers_token_path_without_forwarding_authentication(oauth_http):
    calls = []

    def request(http_request):
        calls.append(http_request)
        if http_request.method == "GET":
            return _reply(
                {
                    "issuer": "https://issuer.test/realm",
                    "token_endpoint": "https://issuer.test/realm/oauth/token",
                }
            )
        return _reply({"token_type": "Bearer", "access_token": _SAMPLE_ACCESS})

    oauth_http(request)
    resolver = ManagedAuthResolver(("https://issuer.test",))
    policy = _oauth_policy(
        discovery_url="https://issuer.test/realm/.well-known/openid-configuration"
    )
    prepared = await resolver.prepare(policy, {"client_id": "id", "client_secret": "secret"})

    assert len(calls) == 2
    assert "authorization" not in calls[0].headers
    assert str(calls[1].url) == "https://issuer.test/realm/oauth/token"
    assert calls[1].headers["authorization"].startswith("Basic ")
    assert prepared.token == _SAMPLE_ACCESS


@pytest.mark.parametrize(
    ("issuer", "token_endpoint"),
    [
        ("https://issuer.test/other", "https://issuer.test/token"),
        ("https://issuer.test/realm", "https://other.test/token"),
        ("https://issuer.test/realm", "https://issuer.test:4444/token"),
        ("https://issuer.test/realm", "https://user@issuer.test/token"),
    ],
)
async def test_managed_oauth_refuses_inconsistent_discovery_before_post(
    oauth_http, issuer, token_endpoint
):
    def request(http_request):
        assert http_request.method == "GET"
        assert "authorization" not in http_request.headers
        return _reply({"issuer": issuer, "token_endpoint": token_endpoint})

    oauth_http(request)
    resolver = ManagedAuthResolver(("https://issuer.test", "https://other.test"))
    policy = _oauth_policy(
        discovery_url="https://issuer.test/realm/.well-known/openid-configuration"
    )
    with pytest.raises(ManagedAuthError):
        await resolver.prepare(policy, {"client_id": "id", "client_secret": "secret"})


async def test_managed_oauth_rejects_unapproved_origin_without_network(oauth_http):
    def request(_http_request):
        pytest.fail("An unapproved OAuth endpoint received a request")

    oauth_http(request)
    resolver = ManagedAuthResolver(("https://issuer.test",))
    insecure_endpoint = "http://issuer.test/token"
    policy = _oauth_policy(token_url=insecure_endpoint)
    with pytest.raises(ManagedAuthError, match="not approved"):
        await resolver.prepare(policy, {"client_id": "id", "client_secret": "secret"})


@pytest.mark.parametrize(
    ("status", "body", "headers"),
    [
        (302, b"", {"location": "https://unexpected.test/target"}),
        (200, b"a" * 65537, {}),
        (200, b"{}", {"content-encoding": "gzip"}),
        (200, b"[]", {}),
        (200, {"token_type": "DPoP", "access_token": "private-sentinel"}, {}),
        (200, {"token_type": "Bearer", "access_token": "secret\r\nheader"}, {}),
    ],
)
async def test_managed_oauth_rejects_unsafe_responses(oauth_http, status, body, headers):
    def request(http_request):
        assert str(http_request.url) == _ISSUER_ENDPOINT
        return _reply(body, status, **headers)

    oauth_http(request)
    resolver = ManagedAuthResolver(("https://issuer.test",))
    policy = _oauth_policy(token_url=_ISSUER_ENDPOINT)
    with pytest.raises(ManagedAuthError) as error:
        await resolver.prepare(policy, {"client_id": "id", "client_secret": "secret"})
    assert "private-sentinel" not in str(error.value)


async def test_managed_bearer_is_only_sent_through_authorized_transport():
    policy = WebAuthPolicy(scope="shared", method="bearer")
    resolver = ManagedAuthResolver(())
    source = _source(policy)
    prepared = await resolver.prepare(policy, {"token": "sample-bearer"})
    assert connect(source, prepared=prepared).transport.headers == {
        "Authorization": "Bearer sample-bearer"
    }
    with pytest.raises(ValueError, match="requires managed credentials"):
        connect(source)
    with pytest.raises(ValueError, match="requires managed credentials"):
        connect(source, token=_SAMPLE_ACCESS, prepared=prepared)
    with pytest.raises(ManagedAuthError, match="bearer token is invalid"):
        await resolver.prepare(policy, {"token": "sample\r\nheader"})


async def test_managed_mtls_loads_uploaded_pair_and_removes_temporary_files(tmp_path, monkeypatch):
    server_ca = certificate_files(tmp_path, "server-ca")
    client_ca = certificate_files(tmp_path, "client-ca")
    _, _, server_cert, server_key = certificate_files(tmp_path, "localhost", server_ca)
    _, _, client_cert, client_key = certificate_files(tmp_path, "client", client_ca)
    workspace = tmp_path / "temporary-upload"
    workspace.mkdir()
    monkeypatch.setattr(
        managed_auth, "TemporaryDirectory", partial(TemporaryDirectory, dir=workspace)
    )
    policy = WebAuthPolicy(scope="personal", method="mtls")
    resolver = ManagedAuthResolver(())
    payload = {
        "certificate": client_cert.read_text(encoding="ascii"),
        "private_key": client_key.read_text(encoding="ascii"),
        "ca_certificate": server_ca[2].read_text(encoding="ascii"),
    }

    prepared = await resolver.prepare(policy, payload)
    assert not list(workspace.iterdir())
    assert prepared.token is None
    assert prepared.tls_context.verify_mode == ssl.CERT_REQUIRED
    assert prepared.tls_context.check_hostname
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(server_cert, server_key)
    server.load_verify_locations(cafile=client_ca[2])
    server.verify_mode = ssl.CERT_REQUIRED
    handshake(server, prepared.tls_context)

    transport = connect(_source(policy), prepared=prepared).transport
    assert not transport.headers
    async with transport.httpx_client_factory(headers={}) as client:
        assert not client.follow_redirects
        assert not client.trust_env
    with pytest.raises(ValueError, match="requires verified client TLS credentials"):
        connect(_source(policy), prepared=PreparedCredentials(token=_SAMPLE_ACCESS))
    with pytest.raises(ManagedAuthError, match="TLS credentials or trust bundle are invalid"):
        await resolver.prepare(policy, payload | {"private_key": "invalid"})
    assert not list(workspace.iterdir())
