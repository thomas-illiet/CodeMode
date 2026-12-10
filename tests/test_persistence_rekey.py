import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import delete

from code_mode_gateway.catalog.config import Manifest
from code_mode_gateway.catalog.published import PublishedCatalog
from code_mode_gateway.catalog.web_auth import CredentialInput, WebAuthPolicy
from code_mode_gateway.persistence import Database, FernetKeyring
from code_mode_gateway.persistence.models import OAuthRecord
from code_mode_gateway.persistence.rekey import RotationCounts, main, rotate_stored_secrets

_OIDC_PURPOSE = "oidc-login"


@pytest.fixture
def rekey_url():
    url = os.getenv("CODEMODE_TEST_REKEY_DATABASE_URL")
    if not url:
        pytest.skip(
            "CODEMODE_TEST_REKEY_DATABASE_URL must point to a dedicated migrated test database."
        )
    return url


async def _install_shared_fixture(database, owner_id, connector_id, token):
    portal = PublishedCatalog(
        database, Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    )
    return await portal.create_connector(
        owner_id,
        endpoint="https://tools.test/mcp",
        connector_id=connector_id,
        namespace=connector_id,
        label="Shared for rotation",
        allowed_tools=[{"name": "read"}],
        authentication=WebAuthPolicy(method="bearer", scope="shared"),
        credentials=CredentialInput(token=token),
    )


async def _install_personal_fixture(database, connector_id, state, browser, access_value):
    async with database.transaction() as store:
        owner = await store.upsert_principal("https://rekey-test.invalid", uuid4().hex)
        owner.is_admin = True
        await store.ensure_connector(connector_id)
        await store.save_credential(
            owner.id, connector_id, method="personal", secrets={"access_token": access_value}
        )
        await store.add_oauth_attempt(
            state,
            browser,
            _OIDC_PURPOSE,
            "fixture oauth verifier",
            None,
            datetime.now(UTC) + timedelta(minutes=5),
        )
        return owner.id


async def test_rekey_rotates_connector_secrets_and_oauth_verifiers(
    rekey_url, monkeypatch, tmp_path, capsys
):
    url = rekey_url
    old_key = Fernet.generate_key()
    new_key = Fernet.generate_key()
    old = Database(url, FernetKeyring({"old": old_key}))
    rotation = Database(url, FernetKeyring({"new": new_key, "old": old_key}))
    reader = Database(url, FernetKeyring({"new": new_key}))
    owner_id = None
    connector_id = f"rekey-{uuid4().hex[:12]}"
    shared_id = f"shared-{uuid4().hex[:12]}"
    shared_value = "fixture-shared-secret"
    draft = None
    state = sha256(uuid4().bytes).digest()
    browser = sha256(uuid4().bytes).digest()
    access_value = "fixture user secret"
    url_file = tmp_path / "database-url"
    url_file.write_text(url, encoding="utf-8")
    keys_file = tmp_path / "fernet.json"
    keys_file.write_text(
        json.dumps({"new": new_key.decode(), "old": old_key.decode()}),
        encoding="utf-8",
    )
    monkeypatch.setenv("CODEMODE_DATABASE_URL_FILE", str(url_file))
    monkeypatch.setenv("CODEMODE_FERNET_KEYRING_FILE", str(keys_file))
    monkeypatch.setattr(sys, "argv", ["rekey", "--batch-size", "1"])
    try:
        await old.check()
        owner_id = await _install_personal_fixture(old, connector_id, state, browser, access_value)
        draft = await _install_shared_fixture(old, owner_id, shared_id, shared_value)
        assert await asyncio.to_thread(main) == 0
        assert "Re-encrypted 2 credentials and 1 OAuth attempts." in capsys.readouterr().out
        assert await rotate_stored_secrets(rotation, batch_size=1) == RotationCounts(0, 0)
        async with reader.transaction() as store:
            credential = await store.read_credential(owner_id, connector_id)
            assert credential is not None
            assert credential.secrets == {"access_token": access_value}
            assert await store.read_catalog_credentials(shared_id) == {"token": shared_value}
            attempt = await store.consume_oauth_attempt(state, browser, _OIDC_PURPOSE)
            assert attempt is not None
            assert attempt.verifier == "fixture oauth verifier"
    finally:
        async with reader.transaction() as store:
            if owner_id is not None:
                await store.delete_connection(owner_id, connector_id)
            if draft is not None:
                await store.delete_catalog_connector(shared_id)
            await store.session.execute(
                delete(OAuthRecord).where(OAuthRecord.state_digest == state)
            )
        await old.close()
        await rotation.close()
        await reader.close()


async def test_rekey_rejects_an_invalid_batch_and_db_advisory_lock_collision(rekey_url):
    first = Database(rekey_url)
    second = Database(rekey_url)
    job_id = uuid4().int % (1 << 63)
    try:
        with pytest.raises(ValueError, match="Batch size"):
            await rotate_stored_secrets(first, batch_size=0)
        async with first.advisory_lock(job_id):
            with pytest.raises(RuntimeError, match="already running"):
                async with second.advisory_lock(job_id):
                    pytest.fail("A concurrent job acquired the same advisory lock.")
        async with second.advisory_lock(job_id):
            pass
    finally:
        await first.close()
        await second.close()


def test_rekey_rejects_missing_db_configuration(monkeypatch, capsys):
    monkeypatch.delenv("CODEMODE_DATABASE_URL_FILE", raising=False)
    monkeypatch.delenv("CODEMODE_DATABASE_URL", raising=False)
    monkeypatch.setattr(sys, "argv", ["rekey"])
    assert main() == 1
    assert "Rekey failed" in capsys.readouterr().err


def test_rekey_rejects_excessive_cli_batch(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["rekey", "--batch-size", "501"])
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert exc_info.value.code == 2
    assert "must be between 1 and 500" in capsys.readouterr().err
