"""Run the portal HTTP service and its managed dependencies."""

import asyncio
import logging
from pathlib import Path

import httpx2
import uvicorn

from code_mode_gateway.catalog.config import load_manifest
from code_mode_gateway.observability.logging import configure_logging
from code_mode_gateway.persistence import Database, FernetKeyring
from code_mode_gateway.portal.app import build_app
from code_mode_gateway.portal.http import Portal
from code_mode_gateway.portal.oidc import OIDCClient
from code_mode_gateway.portal.settings import PortalSettings
from code_mode_gateway.upstreams.personal import ConnectorService

logger = logging.getLogger("code_mode_gateway.portal")


def _read_required(path: Path) -> str:
    """Read a required secret from disk and reject empty content."""
    value = path.read_text().strip()
    if not value:
        raise ValueError("empty secret file")
    return value


async def _serve() -> None:
    """Configure services, serve the portal, and close its database."""
    try:
        settings = PortalSettings()
        client_secret = _read_required(settings.oidc_client_secret_file)
        keyring = FernetKeyring.from_file(settings.codemode_fernet_keyring_file)
        manifest = load_manifest(settings.codemode_manifest)
        database_url = _read_required(settings.codemode_database_url_file)
        database = Database(database_url, keyring)
        connectors = ConnectorService(database, manifest, persistent_catalog=True)
    except Exception:  # noqa: BLE001 - prevent accidental disclosure of configuration values
        logger.error("invalid_portal_settings")  # noqa: TRY400
        raise SystemExit(2) from None

    try:
        async with httpx2.AsyncClient(timeout=10, trust_env=False) as http:
            app = build_app(
                Portal(settings, database, OIDCClient(settings, http, client_secret), connectors)
            )
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="0.0.0.0",  # noqa: S104 - endpoint exposure is managed by deployment
                    port=settings.portal_bind_port,
                    workers=1,
                    access_log=False,
                    proxy_headers=False,
                    log_config=None,
                )
            )
            await server.serve()
    finally:
        await database.close()


def main() -> None:
    """Start the portal server with structured logging."""
    configure_logging()
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
