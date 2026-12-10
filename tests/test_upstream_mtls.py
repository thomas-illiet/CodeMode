import ssl
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from httpx2 import AsyncClient
from pydantic import ValidationError

from code_mode_gateway.catalog.config import Upstream
from code_mode_gateway.upstreams import client as upstream_client
from tests.test_gateway_tls import certificate_files, handshake


def upstream_for(tls, **options):
    settings = {
        "id": "inventory",
        "namespace": "inventory",
        "url": "https://localhost/mcp",
        "allowed_tools": [{"name": "get_asset"}],
        "tls": tls,
    }
    return Upstream.model_validate(settings | options)


@pytest.fixture
def paths(tmp_path):
    return {
        "client_cert_file": tmp_path / "client.pem",
        "client_key_file": tmp_path / "client.key",
        "ca_file": tmp_path / "ca.pem",
    }


@pytest.mark.parametrize("name", ["client_cert_file", "client_key_file", "ca_file"])
def test_upstream_tls_requires_absolute_paths(paths, name):
    with pytest.raises(ValidationError, match="require absolute paths"):
        upstream_for(paths | {name: Path("relative.pem")})


@pytest.mark.parametrize("name", ["client_cert_file", "client_key_file"])
def test_upstream_tls_requires_certificate_and_key(paths, name):
    paths.pop(name)
    with pytest.raises(ValidationError, match="Field required"):
        upstream_for(paths)


def test_upstream_mtls_requires_https_and_managed_credentials(paths):
    with pytest.raises(ValidationError, match="requires an HTTPS endpoint"):
        upstream_for(paths, url="http://localhost/mcp")
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        upstream_for(paths | {"verify": False})

    source = upstream_for(paths)
    assert source.credential_mode == "mtls"
    assert not source.is_personal
    outgoing = upstream_client.connect(source).transport
    assert not outgoing.headers
    sample = "fixture-per-user"
    with pytest.raises(ValueError, match="does not accept a personal token"):
        upstream_client.connect(source, token=sample)
    header = {"header": "X-API-Key", "value": "{token}"}
    with pytest.raises(ValidationError, match="fixed token"):
        upstream_for(paths, auth=header)

    configured = upstream_for(paths, auth=header | {"token": "shared-fixture"})
    assert configured.credential_mode == "mtls"
    assert not configured.is_personal
    assert upstream_client.connect(configured).transport.headers == {"X-API-Key": "shared-fixture"}
    with pytest.raises(ValueError, match="uses its configured token"):
        upstream_client.connect(configured, token=sample)


@pytest.fixture
def materials(tmp_path):
    server_ca = certificate_files(tmp_path, "upstream-ca")
    client_ca = certificate_files(tmp_path, "service-client-ca")
    alternate_ca = certificate_files(tmp_path, "alternate-client-ca")
    host = certificate_files(tmp_path, "localhost", server_ca)
    other_host = certificate_files(tmp_path, "other.test", server_ca)
    primary = certificate_files(tmp_path, "service-client", client_ca)
    alternate = certificate_files(tmp_path, "alternate-client", alternate_ca)
    return SimpleNamespace(
        primary=primary,
        alternate=alternate,
        client_ca=client_ca[2],
        alternate_ca=alternate_ca[2],
        host=host[2:],
        other_host=other_host[2:],
        paths={
            "client_cert_file": primary[2],
            "client_key_file": primary[3],
            "ca_file": server_ca[2],
        },
    )


def upstream_server(host, client_ca):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*host)
    context.load_verify_locations(cafile=client_ca)
    context.verify_mode = ssl.CERT_REQUIRED
    return context


@pytest.fixture
def observed_http_clients(monkeypatch):
    calls = []

    def observe(**options):
        calls.append(options)
        return AsyncClient(**options)

    monkeypatch.setattr(upstream_client, "AsyncClient", observe)
    return calls


async def verified_context(transport, observations):
    factory = transport.httpx_client_factory
    assert factory is not None
    async with factory(headers=transport.headers) as client:
        assert not client.follow_redirects
        assert not client.trust_env
    context = observations[-1]["verify"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
    return context


async def test_mtls_handshake_requires_client_certificate_and_validates_host(
    materials, observed_http_clients, monkeypatch, tmp_path
):
    keylog = tmp_path / "ambient-keylog"
    monkeypatch.setenv("SSLKEYLOGFILE", str(keylog))
    server = upstream_server(materials.host, materials.client_ca)
    transport = upstream_client.connect(upstream_for(materials.paths)).transport
    context = await verified_context(transport, observed_http_clients)
    assert context.cert_store_stats()["x509_ca"] == 1
    handshake(server, context)
    assert not keylog.exists()

    no_cert = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    no_cert.load_verify_locations(cafile=materials.paths["ca_file"])
    with pytest.raises(ssl.SSLError):
        handshake(server, no_cert)

    wrong_hostname = upstream_server(materials.other_host, materials.client_ca)
    with pytest.raises(ssl.SSLCertVerificationError, match="Hostname mismatch"):
        handshake(wrong_hostname, context)

    wrong_ca = upstream_for(materials.paths | {"ca_file": materials.alternate_ca})
    untrusted = await verified_context(
        upstream_client.connect(wrong_ca).transport, observed_http_clients
    )
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(server, untrusted)


async def test_transport_reloads_mounted_certificates_and_defaults_to_builtin_trust(
    materials, observed_http_clients, monkeypatch
):
    transport = upstream_client.connect(upstream_for(materials.paths)).transport
    original = await verified_context(transport, observed_http_clients)
    settings = materials.paths
    settings["client_cert_file"].write_bytes(materials.alternate[2].read_bytes())
    settings["client_key_file"].write_bytes(materials.alternate[3].read_bytes())
    rotated = await verified_context(transport, observed_http_clients)

    server = upstream_server(materials.host, materials.client_ca)
    updated = upstream_server(materials.host, materials.alternate_ca)
    handshake(server, original)
    handshake(updated, rotated)
    with pytest.raises(ssl.SSLError):
        handshake(server, rotated)

    monkeypatch.setenv("SSL_CERT_FILE", str(settings["ca_file"]))
    default = upstream_for(settings | {"ca_file": None})
    context = await verified_context(
        upstream_client.connect(default).transport, observed_http_clients
    )
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(updated, context)


async def test_separate_upstream_clients_present_only_their_own_certificate(
    materials, observed_http_clients
):
    source = upstream_for(materials.paths)
    other = upstream_for(
        materials.paths
        | {
            "client_cert_file": materials.alternate[2],
            "client_key_file": materials.alternate[3],
        },
        id="other",
        namespace="other",
    )
    primary = await verified_context(
        upstream_client.connect(source).transport, observed_http_clients
    )
    alternate = await verified_context(
        upstream_client.connect(other).transport, observed_http_clients
    )
    primary_server = upstream_server(materials.host, materials.client_ca)
    alternate_server = upstream_server(materials.host, materials.alternate_ca)
    handshake(primary_server, primary)
    handshake(alternate_server, alternate)
    with pytest.raises(ssl.SSLError):
        handshake(primary_server, alternate)


@pytest.mark.parametrize("problem", ["missing", "malformed", "encrypted", "wrong-cert", "leaf-ca"])
def test_tls_files_fail_closed_without_prompt_or_path_diagnostics(
    materials, tmp_path, capfd, problem
):
    bad_file = tmp_path / f"{problem}.pem"
    settings = materials.paths.copy()
    if problem == "missing":
        settings["client_key_file"] = bad_file
    elif problem == "malformed":
        bad_file.write_text("invalid fixture key material", encoding="utf-8")
        settings["client_key_file"] = bad_file
    elif problem == "encrypted":
        bad_file.write_bytes(
            materials.primary[1].private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.BestAvailableEncryption(b"encrypted-test-phrase"),
            )
        )
        settings["client_key_file"] = bad_file
    elif problem == "wrong-cert":
        settings["client_cert_file"] = materials.alternate[2]
    else:
        settings["ca_file"] = materials.host[0]

    factory = upstream_client.connect(upstream_for(settings)).transport.httpx_client_factory
    assert factory is not None
    with pytest.raises(ValueError, match="TLS credentials or trust bundle") as error:
        factory()
    assert str(tmp_path) not in str(error.value)
    assert "fixture key material" not in str(error.value)
    captured = capfd.readouterr()
    assert not captured.out
    assert not captured.err
