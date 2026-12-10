"""Seed the editable connector catalog from the operator-approved manifest."""

import asyncio
import os
from pathlib import Path

from code_mode_gateway.catalog.config import load_manifest
from code_mode_gateway.catalog.published import PublishedCatalog
from code_mode_gateway.persistence import Database
from code_mode_gateway.persistence.database import database_url_from_env


async def _bootstrap() -> None:
    """Load the approved manifest and seed the persistent catalog."""
    manifest = load_manifest(Path(os.environ["CODEMODE_MANIFEST"]))
    database = Database(database_url_from_env())
    try:
        await database.check()
        await PublishedCatalog(database, manifest).bootstrap()
    finally:
        await database.close()


def main() -> None:
    """Run catalog bootstrap while suppressing sensitive failure details."""
    try:
        asyncio.run(_bootstrap())
    except Exception:  # noqa: BLE001 - never print deployment settings or secret paths
        raise SystemExit("Connector catalog bootstrap failed.") from None


if __name__ == "__main__":
    main()
