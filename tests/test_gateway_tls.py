import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from starlette.applications import Starlette

from code_mode_gateway.transport.gateway import tls_options
from code_mode_gateway.transport.settings import ManagedSettings


def certificate_files(tmp_path, name, issuer=None):
    private = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer[0].subject if issuer is not None else subject)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=issuer is None, path_length=None), critical=True)
    )
    if issuer is not None:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False
        )
    certificate = builder.sign(issuer[1] if issuer else private, hashes.SHA256())
    cert_path = tmp_path / f"{name}.pem"
    key_path = tmp_path / f"{name}.key"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return certificate, private, cert_path, key_path


def handshake(server_context, client_context):
    server_input, server_output = ssl.MemoryBIO(), ssl.MemoryBIO()
    client_input, client_output = ssl.MemoryBIO(), ssl.MemoryBIO()
    server = server_context.wrap_bio(server_input, server_output, server_side=True)
    client = client_context.wrap_bio(client_input, client_output, server_hostname="localhost")
    finished = set()
    for _ in range(10):
        for endpoint, output, peer in (
            (client, client_output, server_input),
            (server, server_output, client_input),
        ):
            try:
                endpoint.do_handshake()
            except ssl.SSLWantReadError:
                pass
            else:
                finished.add(endpoint)
            if packet := output.read():
                peer.write(packet)
        if len(finished) == 2:
            return
    pytest.fail("TLS handshake did not finish")


def test_trusted_runtime_config_requires_client_signed_by_dedicated_proxy_ca(tmp_path):
    server_ca = certificate_files(tmp_path, "server-ca")
    client_ca = certificate_files(tmp_path, "proxy-ca")
    _, _, server_cert, server_key = certificate_files(tmp_path, "localhost", server_ca)
    _, _, client_cert, client_key = certificate_files(tmp_path, "trusted-proxy", client_ca)
    _, _, other_cert, other_key = certificate_files(tmp_path, "untrusted-client", server_ca)

    settings = ManagedSettings(
        auth_mode="trusted_header",
        trusted_source="proxy",
        database_url_file=Path("unused-database"),
        fernet_keyring_file=Path("unused-keyring"),
        mcp_tls_cert_file=server_cert,
        mcp_tls_key_file=server_key,
        mcp_client_ca_file=client_ca[2],
    )
    config = uvicorn.Config(Starlette(), **tls_options(settings))
    config.load()
    assert config.ssl.verify_mode == ssl.CERT_REQUIRED
    bearer_settings = settings.model_copy(
        update={"auth_mode": "bearer", "trusted_source": None, "mcp_client_ca_file": None}
    )
    assert "ssl_cert_reqs" not in tls_options(bearer_settings)
    with pytest.raises(ValueError, match="does not contain a CA"):
        tls_options(settings.model_copy(update={"mcp_client_ca_file": client_cert}))

    client = ssl.create_default_context(cafile=server_ca[2])
    with pytest.raises(ssl.SSLError):
        handshake(config.ssl, client)
    client.load_cert_chain(other_cert, other_key)
    with pytest.raises(ssl.SSLError):
        handshake(config.ssl, client)
    client.load_cert_chain(client_cert, client_key)
    handshake(config.ssl, client)
