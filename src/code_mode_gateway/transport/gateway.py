"""Launch the managed Code Mode MCP gateway process."""

import argparse
import logging
import ssl
from typing import TypedDict

import uvicorn

from code_mode_gateway.catalog.config import load_manifest
from code_mode_gateway.catalog.provider import CatalogProvider, ManagedCatalogAccess
from code_mode_gateway.observability.logging import configure_logging
from code_mode_gateway.observability.metrics import Metrics
from code_mode_gateway.observability.tracing import configure_tracing
from code_mode_gateway.persistence import Database, FernetKeyring
from code_mode_gateway.transport.auth import GatewayAuthority
from code_mode_gateway.transport.server import build_app
from code_mode_gateway.transport.settings import ManagedSettings
from code_mode_gateway.upstreams.personal import ConnectorService
from code_mode_gateway.usage.redis_buffer import RedisUsageBuffer, redis_url_from_env

logger = logging.getLogger("code_mode_gateway.startup")


class TlsOptions(TypedDict, total=False):
    """Describe TLS keyword arguments accepted by Uvicorn."""

    ssl_certfile: str
    ssl_keyfile: str
    ssl_ca_certs: str
    ssl_cert_reqs: ssl.VerifyMode


def tls_options(settings: ManagedSettings) -> TlsOptions:
    """Validate managed TLS material and build Uvicorn TLS options."""
    certfile, keyfile = settings.mcp_tls_cert_file, settings.mcp_tls_key_file
    if certfile is None or keyfile is None:
        return {}
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile, keyfile)
    options: TlsOptions = {"ssl_certfile": str(certfile), "ssl_keyfile": str(keyfile)}
    if settings.mcp_client_ca_file is not None:
        context.load_verify_locations(cafile=settings.mcp_client_ca_file)
        if context.cert_store_stats()["x509_ca"] == 0:
            raise ValueError("The trusted proxy CA file does not contain a CA certificate.")
        options["ssl_ca_certs"] = str(settings.mcp_client_ca_file)
        options["ssl_cert_reqs"] = ssl.CERT_REQUIRED
    return options


def main(argv: list[str] | None = None) -> None:
    """Parse gateway mode, construct dependencies, and run Uvicorn."""
    parser = argparse.ArgumentParser(description="Run the managed Code Mode MCP gateway.")
    parser.add_argument("--mode", choices=("bearer", "trusted-header"))
    mode = parser.parse_args(argv).mode

    configure_logging()
    try:
        settings = (
            ManagedSettings()
            if mode is None
            else ManagedSettings(auth_mode="bearer" if mode == "bearer" else "trusted_header")
        )
        tls = tls_options(settings)
        manifest = load_manifest(settings.manifest)
        database = Database(
            settings.resolve_database_url(),
            keyring=FernetKeyring.from_file(settings.fernet_keyring_file),
        )
        authority = GatewayAuthority(database, trusted_source=settings.trusted_source)
        metrics = Metrics()
        connectors = ConnectorService(database, manifest, persistent_catalog=True)
        redis_url = redis_url_from_env()
        usage = RedisUsageBuffer(redis_url) if redis_url else None
        catalog = CatalogProvider(
            manifest,
            metrics,
            managed=ManagedCatalogAccess(authority, connectors),
            load_catalog=connectors.current,
            usage=usage,
        )
        app = build_app(settings, catalog, metrics, authority=authority, usage=usage)
    except Exception:  # noqa: BLE001 - avoid printing configuration or secret paths
        logger.error("invalid_mcp_configuration")  # noqa: TRY400
        raise SystemExit(2) from None

    tracer = configure_tracing() if settings.otlp_enabled else None
    try:
        uvicorn.run(
            app,
            host="0.0.0.0",  # noqa: S104 - exposure is managed by Compose and OpenShift
            port=settings.port,
            workers=1,
            access_log=False,
            proxy_headers=False,
            log_config=None,
            timeout_graceful_shutdown=65,
            **tls,
        )
    finally:
        if tracer is not None:
            tracer.shutdown()


if __name__ == "__main__":
    main()
