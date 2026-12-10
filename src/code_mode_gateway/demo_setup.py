"""Provision short-lived development certificates into separate Compose volumes."""

import argparse
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _authority(name: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    """Create a short-lived elliptic-curve certificate authority."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=14))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    return key, certificate


def _leaf(
    authority: tuple[ec.EllipticCurvePrivateKey, x509.Certificate],
    name: str,
    purpose: x509.ObjectIdentifier,
) -> tuple[bytes, bytes]:
    """Issue a short-lived leaf certificate for one TLS purpose."""
    signing_key, ca = authority
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=7))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([purpose]), critical=True)
        .sign(signing_key, hashes.SHA256())
    )
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return private, leaf.public_bytes(serialization.Encoding.PEM)


def _write(directory: Path, name: str, data: bytes) -> None:
    """Write certificate material with group-readable permissions."""
    target = directory / name
    target.write_bytes(data)
    target.chmod(0o640)


def _provision_pair(  # noqa: PLR0913 - explicit mount paths and certificate identities
    server: Path,
    client: Path,
    hostname: str,
    identity: str,
    *,
    issuer: str,
    rotate: bool,
) -> None:
    """Provision mutually trusted server and client certificate volumes."""
    files = (
        server / "server.key",
        server / "server.pem",
        server / "client-ca.pem",
        client / "client.key",
        client / "client.pem",
        client / "server-ca.pem",
    )
    if not rotate and all(path.is_file() for path in files):
        return
    server_ca = _authority(f"{issuer} server CA")
    client_ca = _authority(f"{issuer} source CA")
    server_key, server_cert = _leaf(server_ca, hostname, ExtendedKeyUsageOID.SERVER_AUTH)
    client_key, client_cert = _leaf(client_ca, identity, ExtendedKeyUsageOID.CLIENT_AUTH)
    _write(server, "server.key", server_key)
    _write(server, "server.pem", server_cert)
    _write(server, "client-ca.pem", client_ca[1].public_bytes(serialization.Encoding.PEM))
    _write(client, "client.key", client_key)
    _write(client, "client.pem", client_cert)
    _write(client, "server-ca.pem", server_ca[1].public_bytes(serialization.Encoding.PEM))


def main(*, rotate: bool = False) -> None:
    """Provision both demo mTLS pairs, optionally replacing existing files."""
    _provision_pair(
        Path("/demo-server-tls"),
        Path("/demo-client-tls"),
        "mcp-trusted",
        "demo-source",
        issuer="CodeMode demo",
        rotate=rotate,
    )
    _provision_pair(
        Path("/demo-upstream-server-tls"),
        Path("/demo-upstream-client-tls"),
        "secure-inventory",
        "codemode-inventory-client",
        issuer="CodeMode secure inventory",
        rotate=rotate,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rotate", action="store_true", help="Replace demo certificates.")
    main(rotate=parser.parse_args().rotate)
