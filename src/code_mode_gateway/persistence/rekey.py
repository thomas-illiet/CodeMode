"""Re-encrypt stored SaaS credentials and pending OAuth verifiers with the active key."""

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from code_mode_gateway.persistence.crypto import (
    FernetKeyring,
    catalog_binding,
    connection_binding,
    oauth_binding,
)
from code_mode_gateway.persistence.database import Database, Store, database_url_from_env
from code_mode_gateway.persistence.models import (
    CatalogSecret,
    Connection,
    ConnectionSecret,
    OAuthRecord,
)

_REKEY_JOB_ID = 0x434D4752454B4559
_JOB_DEADLINE_SECONDS = 900
_MAX_BATCH_SIZE = 500


@dataclass(frozen=True)
class RotationCounts:
    """Count credentials and OAuth attempts re-encrypted by a rotation."""

    credentials: int
    oauth_attempts: int


async def _rotate_credentials(store: Store, batch_size: int) -> tuple[int, int]:
    """Rotate one locked batch of principal connection credentials."""
    connections = {
        row.id: row
        for row in await store.session.scalars(
            select(Connection)
            .join(ConnectionSecret)
            .where(ConnectionSecret.key_id != store.keyring.active_id)
            .order_by(Connection.id)
            .limit(batch_size)
            .with_for_update(of=Connection),
        )
    }
    if not connections:
        return (0, 0)
    # Read again after obtaining the locks to see a refresh that committed while waiting.
    secrets = list(
        await store.session.scalars(
            select(ConnectionSecret).where(
                ConnectionSecret.connection_id.in_(connections),
                ConnectionSecret.key_id != store.keyring.active_id,
            ),
        ),
    )
    for secret in secrets:
        connection = connections[secret.connection_id]
        rotated = store.keyring.rotate(
            secret.ciphertext,
            key_id=secret.key_id,
            binding=connection_binding(
                connection.id, connection.principal_id, connection.connector_id
            ),
        )
        secret.ciphertext = rotated.ciphertext
        secret.key_id = rotated.key_id
    return len(connections), len(secrets)


async def _rotate_catalog_credentials(store: Store, batch_size: int) -> int:
    """Rotate one locked batch of shared catalog credentials."""
    secrets = list(
        await store.session.scalars(
            select(CatalogSecret)
            .where(CatalogSecret.key_id != store.keyring.active_id)
            .order_by(CatalogSecret.connector_id)
            .limit(batch_size)
            .with_for_update()
        )
    )
    for secret in secrets:
        rotated = store.keyring.rotate(
            secret.ciphertext, key_id=secret.key_id, binding=catalog_binding(secret.connector_id)
        )
        secret.ciphertext = rotated.ciphertext
        secret.key_id = rotated.key_id
    return len(secrets)


async def _rotate_oauth_attempts(store: Store, batch_size: int) -> int:
    """Rotate one locked batch of unexpired OAuth verifiers."""
    attempts = list(
        await store.session.scalars(
            select(OAuthRecord)
            .where(
                OAuthRecord.verifier_key_id != store.keyring.active_id,
                OAuthRecord.expires_at > func.now(),
            )
            .order_by(OAuthRecord.state_digest)
            .limit(batch_size)
            .with_for_update(),
        ),
    )
    for attempt in attempts:
        rotated = store.keyring.rotate(
            attempt.verifier_ciphertext,
            key_id=attempt.verifier_key_id,
            binding=oauth_binding(
                attempt.state_digest,
                attempt.binding_digest,
                attempt.purpose,
                attempt.principal_id,
                attempt.connector_id,
            ),
        )
        attempt.verifier_ciphertext = rotated.ciphertext
        attempt.verifier_key_id = rotated.key_id
    return len(attempts)


async def rotate_stored_secrets(database: Database, *, batch_size: int = 100) -> RotationCounts:
    """Rotate every stored secret under one bounded maintenance lock."""
    if not 1 <= batch_size <= _MAX_BATCH_SIZE:
        raise ValueError(f"Batch size must be between 1 and {_MAX_BATCH_SIZE}.")
    credentials = oauth_attempts = 0
    async with asyncio.timeout(_JOB_DEADLINE_SECONDS), database.advisory_lock(_REKEY_JOB_ID):
        while True:
            async with database.transaction() as store:
                await store.session.execute(text("SET LOCAL lock_timeout = '10s'"))
                await store.session.execute(text("SET LOCAL statement_timeout = '30s'"))
                locked, credential_batch = await _rotate_credentials(store, batch_size)
                catalog_batch = await _rotate_catalog_credentials(store, batch_size)
                attempt_batch = await _rotate_oauth_attempts(store, batch_size)
            credentials += credential_batch + catalog_batch
            oauth_attempts += attempt_batch
            if not (locked or catalog_batch or attempt_batch):
                return RotationCounts(credentials, oauth_attempts)


async def _run(batch_size: int) -> RotationCounts:
    """Build maintenance dependencies and run one complete rotation."""
    url = database_url_from_env()
    keyring = FernetKeyring.from_file(os.environ["CODEMODE_FERNET_KEYRING_FILE"])
    database = Database(url, keyring)
    try:
        await database.check()
        return await rotate_stored_secrets(database, batch_size=batch_size)
    finally:
        await database.close()


def main() -> int:
    """Run secret rotation from the command line and return its exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.batch_size <= _MAX_BATCH_SIZE:
        parser.error(f"--batch-size must be between 1 and {_MAX_BATCH_SIZE}.")
    try:
        counts = asyncio.run(_run(args.batch_size))
    except (KeyError, OSError, RuntimeError, SQLAlchemyError, TimeoutError, ValueError):
        sys.stderr.write(
            "Rekey failed. Check the maintenance connection and Fernet keyring, then retry.\n"
        )
        return 1
    sys.stdout.write(
        f"Re-encrypted {counts.credentials} credentials "
        f"and {counts.oauth_attempts} OAuth attempts.\n",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
