"""Provision the first portal administrator from the command line."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from code_mode_gateway.persistence import Database
from code_mode_gateway.persistence.accounts import AccountConflictError, AccountNotFoundError


async def bootstrap(database_url: str, issuer: str, subject: str) -> bool:
    """Promote an existing OIDC principal to the initial administrator."""
    database = Database(database_url)
    try:
        async with database.transaction() as store:
            principal, changed = await store.bootstrap_admin(issuer, subject)
            if changed:
                await store.audit(None, "admin.account.bootstrap", target_principal_id=principal.id)
            return changed
    finally:
        await database.close()


def main(argv: list[str] | None = None) -> None:
    """Parse bootstrap arguments and report whether provisioning changed state."""
    parser = argparse.ArgumentParser(description="Provision the first portal administrator.")
    parser.add_argument(
        "--issuer", required=True, help="Exact OIDC issuer for the existing account"
    )
    parser.add_argument(
        "--subject", required=True, help="Exact OIDC subject for the existing account"
    )
    parser.add_argument("--database-url-file", type=Path, help="File containing the PostgreSQL URL")
    args = parser.parse_args(argv)
    path = args.database_url_file
    if path is None:
        configured_path = os.environ.get("CODEMODE_DATABASE_URL_FILE")
        if not configured_path:
            parser.error("Provide --database-url-file or CODEMODE_DATABASE_URL_FILE.")
        path = Path(configured_path)
    try:
        database_url = path.read_text(encoding="utf-8").strip()
        changed = asyncio.run(bootstrap(database_url, args.issuer, args.subject))
    except (AccountConflictError, AccountNotFoundError) as error:
        parser.exit(2, f"{error}\n")
    except Exception:  # noqa: BLE001 - prevent connection details from appearing in CLI output
        parser.exit(2, "Unable to initialize the portal administrator.\n")
    message = "Administrator created." if changed else "Administrator already configured."
    sys.stdout.write(f"{message}\n")


if __name__ == "__main__":
    main()
