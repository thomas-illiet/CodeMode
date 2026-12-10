import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx2
import pytest
from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from mcp_types import ToolAnnotations
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from code_mode_gateway.catalog.access import BearerPrincipal
from code_mode_gateway.catalog.config import Manifest, Upstream
from code_mode_gateway.catalog.provider import CatalogProvider, ManagedCatalogAccess
from code_mode_gateway.catalog.published import (
    CatalogAccessResetRequired,
    CatalogAuthenticationError,
    CatalogConflictError,
    CatalogConnectionChange,
    CatalogEndpointError,
    CatalogIdentifierConflictError,
    CatalogNotFoundError,
    CatalogValidationError,
    PublishedCatalog,
)
from code_mode_gateway.catalog.web_auth import CredentialInput, WebAuthPolicy
from code_mode_gateway.observability.metrics import Metrics
from code_mode_gateway.persistence import (
    MCP_TOOL_SCOPE,
    Database,
    FernetKeyring,
    McpToken,
    RevisionConflictError,
    SecretUnavailableError,
    Store,
)
from code_mode_gateway.persistence.accounts import (
    AccountConflictError,
    AccountForbiddenError,
    AccountNotFoundError,
)
from code_mode_gateway.persistence.database import postgres_url
from code_mode_gateway.persistence.models import (
    AuditEvent,
    CatalogDefinition,
    CatalogImportRecord,
    CatalogSecret,
    Connection,
    ConnectionSecret,
    Connector,
    OAuthRecord,
    Principal,
    ServiceAccountCredential,
)
from code_mode_gateway.portal.app import build_app
from code_mode_gateway.portal.http import Portal
from code_mode_gateway.portal.settings import PortalSettings
from code_mode_gateway.transport.server import build_server
from code_mode_gateway.upstreams.personal import ConnectorError, ConnectorService


@pytest.fixture
def keyring():
    return FernetKeyring({"current": Fernet.generate_key()})


@pytest.fixture
async def database(keyring):
    url = os.getenv("CODEMODE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("CODEMODE_TEST_DATABASE_URL is required for PostgreSQL integration tests.")
    db = Database(url, keyring)
    await db.check()
    try:
        yield db
    finally:
        await db.close()


@pytest.fixture
async def mcp_database(keyring):
    url = os.getenv("CODEMODE_TEST_MCP_DATABASE_URL")
    if not url:
        pytest.skip("CODEMODE_TEST_MCP_DATABASE_URL is required for PostgreSQL role tests.")
    db = Database(url, keyring)
    await db.check()
    try:
        yield db
    finally:
        await db.close()


def _digest(value):
    return sha256(value.encode()).digest()


async def _principal(db):
    async with db.transaction() as store:
        return await store.upsert_principal("https://test-issuer.invalid", uuid4().hex)


@pytest.fixture
async def service_account_portal(database, tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    host = "https://portal.example.test"
    settings = PortalSettings(
        portal_public_url=host,
        portal_mcp_url="https://mcp.example.test/mcp",
        portal_frontend_dir=tmp_path,
        oidc_issuer="https://idp.example.test",
        oidc_client_id="portal",
        oidc_client_secret_file=tmp_path / "oidc",
        codemode_database_url_file=tmp_path / "db",
        codemode_fernet_keyring_file=tmp_path / "fernet",
    )
    app = build_app(Portal(settings, database, None, None))
    admin = await _principal(database)
    handle, csrf = uuid4().hex, uuid4().hex
    async with database.transaction() as store:
        await store.session.execute(
            update(Principal).where(Principal.id == admin.id).values(is_admin=True)
        )
        await store.create_session(
            admin.id, _digest(handle), _digest(csrf), datetime.now(UTC) + timedelta(hours=1)
        )

    @asynccontextmanager
    async def client(**kwargs):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=host, **kwargs
        ) as http:
            yield http

    headers = {"Origin": host, "X-CSRF-Token": csrf}
    cookies = {"__Host-codemode_session": handle, "__Host-codemode_csrf": csrf}
    async with client(cookies=cookies, headers=headers) as administrator, client() as member:
        yield administrator, member, {"Origin": host}, client


_SERVICE_ACCOUNTS = "/api/v1/admin/service-accounts"
_SESSION = "/api/v1/session"


async def _create_service_account(admin):
    login = f"Automation-{uuid4().hex}"
    response = await admin.post(
        _SERVICE_ACCOUNTS, json={"login": login, "display_name": "Inventory automation"}
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    issued = response.json()
    assert issued["account"]["login"] == login.lower()
    return login, issued["account"]["id"], issued["password"]


async def test_service_account_directory_permissions_and_secret_storage(
    service_account_portal, database, mcp_database
):
    admin, member, _, _ = service_account_portal
    assert (await member.get(_SERVICE_ACCOUNTS)).status_code == 401
    assert (
        await admin.post(
            _SERVICE_ACCOUNTS,
            json={"login": "fixture-csrf", "display_name": "Fixture"},
            headers={"X-CSRF-Token": "invalid"},
        )
    ).status_code == 403
    login, account_id, password = await _create_service_account(admin)
    assert (
        await admin.post(
            _SERVICE_ACCOUNTS, json={"login": login.lower(), "display_name": "Duplicate"}
        )
    ).status_code == 409
    path = f"{_SERVICE_ACCOUNTS}/{account_id}"
    edited = await admin.patch(path, json={"display_name": "Renamed automation"})
    assert edited.json()["display_name"] == "Renamed automation"
    assert edited.json()["login"] == login.lower()
    assert (await admin.patch(path, json={"login": "different"})).status_code == 422
    directory = (await admin.get(_SERVICE_ACCOUNTS, params={"q": login})).json()
    assert [row["id"] for row in directory["items"]] == [account_id]
    assert password not in str(directory)
    assert "password_hash" not in directory["items"][0]
    assert (await admin.get(f"{path}/usage")).status_code == 200
    users = (await admin.get("/api/v1/admin/users", params={"q": login})).json()
    assert users["total"] == 0
    user_path = f"/api/v1/admin/users/{account_id}"
    assert (await admin.patch(f"{user_path}/role", json={"role": "admin"})).status_code == 404
    assert (await admin.delete(user_path)).status_code == 404
    async with database.transaction() as store:
        record = await store.service_account_login(login.lower())
        assert record is not None
        _, password_hash = record
        assert password_hash.startswith("$argon2id$")
        assert PasswordHasher().verify(password_hash, password)
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with mcp_database.transaction() as store:
            await store.service_account_login(login.lower())
    with pytest.raises(IntegrityError, match="ck_principals_account_type"):
        async with database.transaction() as store:
            await store.session.execute(
                update(Principal).where(Principal.id == UUID(account_id)).values(is_admin=True)
            )
    assert (await admin.delete(path)).status_code == 204
    async with database.transaction() as store:
        assert await store.service_account_login(login.lower()) is None


async def test_service_account_login_and_revocation_lifecycle(service_account_portal):
    admin, member, origin, client = service_account_portal
    login, account_id, password = await _create_service_account(admin)
    path = f"{_SERVICE_ACCOUNTS}/{account_id}"
    credentials = {"login": login, "password": password}
    assert (await member.get(_SESSION)).json()["service_account_login_enabled"]
    assert (await member.post(_SESSION, json=credentials)).status_code == 403
    unknown = await member.post(_SESSION, headers=origin, json=credentials | {"login": "unknown"})
    wrong = await member.post(_SESSION, headers=origin, json=credentials | {"password": "wrong"})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()
    signed_in = await member.post(_SESSION, headers=origin, json=credentials)
    assert signed_in.status_code == 200
    assert "Secure" in signed_in.headers["set-cookie"]
    session = (await member.get(_SESSION)).json()
    assert session["user"]["account_type"] == "service_account"
    assert session["user"]["role"] == "user"
    assert session["user"]["id"] == account_id
    assert (await member.get(_SERVICE_ACCOUNTS)).status_code == 403
    headers = origin | {"X-CSRF-Token": session["csrf_token"]}
    tokens = "/api/v1/mcp-tokens"
    issued = await member.post(tokens, headers=headers, json={"label": "Lifecycle test"})
    assert issued.status_code == 201
    rotated = await admin.post(f"{path}/password")
    assert rotated.status_code == 200
    new_password = rotated.json()["password"]
    assert new_password != password
    assert (await member.get(_SESSION)).json()["user"]["id"] == account_id
    assert (await member.get(tokens)).json()["items"][0]["revoked_at"] is None
    async with client(headers=origin) as fresh:
        assert (await fresh.post(_SESSION, json=credentials)).status_code == 401
        credentials["password"] = new_password
        assert (await fresh.post(_SESSION, json=credentials)).status_code == 200
        suspension = f"{path}/suspension"
        assert (await admin.put(suspension, json={"suspended": True})).status_code == 204
        assert (await fresh.get(_SESSION)).json()["user"] is None
        denied = await fresh.post(_SESSION, json=credentials)
        assert denied.status_code == 401
        assert denied.json() == wrong.json()
        assert (await admin.put(suspension, json={"suspended": False})).status_code == 204
        resumed = await fresh.post(_SESSION, json=credentials)
        assert resumed.status_code == 200
        assert (await fresh.get(tokens)).json()["items"][0]["revoked_at"] is not None
        logout_headers = origin | {"X-CSRF-Token": resumed.json()["csrf_token"]}
        assert (await fresh.delete(_SESSION, headers=logout_headers)).status_code == 204
        assert (await fresh.get(_SESSION)).json()["user"] is None
    assert (await member.get(_SESSION)).json()["user"] is None
    assert (await admin.delete(path)).status_code == 204


async def test_service_account_rehash_keeps_password_change_date(service_account_portal, database):
    admin, member, origin, _ = service_account_portal
    login, account_id, password = await _create_service_account(admin)
    previous_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(password)
    async with database.transaction() as store:
        credential = await store.session.get(ServiceAccountCredential, UUID(account_id))
        assert credential is not None
        credential.password_hash = previous_hash
        changed_at = credential.password_changed_at
    response = await member.post(
        _SESSION, headers=origin, json={"login": login, "password": password}
    )
    assert response.status_code == 200
    async with database.transaction() as store:
        credential = await store.session.get(ServiceAccountCredential, UUID(account_id))
        assert credential is not None
        assert credential.password_hash != previous_hash
        assert credential.password_changed_at == changed_at
    assert (await admin.delete(f"{_SERVICE_ACCOUNTS}/{account_id}")).status_code == 204


async def test_service_account_endpoints_reject_oidc_targets(service_account_portal):
    admin, member, origin, _ = service_account_portal
    principal_id = (await admin.get(_SESSION)).json()["user"]["id"]
    path = f"{_SERVICE_ACCOUNTS}/{principal_id}"
    assert (await admin.get(_SERVICE_ACCOUNTS)).status_code == 200
    assert (await admin.get(f"{path}/usage")).status_code == 404
    assert (await admin.patch(path, json={"display_name": "Should not change"})).status_code == 404
    assert (await admin.post(f"{path}/password")).status_code == 404
    assert (await admin.put(f"{path}/suspension", json={"suspended": True})).status_code == 404
    assert (await admin.delete(path)).status_code == 404
    assert (
        await member.post(
            _SESSION, headers=origin, data={"login": "fixture-local", "password": "invalid"}
        )
    ).status_code == 415


def test_fernet_binding_and_rotation(tmp_path):
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    filename = tmp_path / "keyring.json"
    filename.write_text(json.dumps({"new": new_key, "old": old_key}), encoding="utf-8")
    old = FernetKeyring({"old": old_key})
    rolling = FernetKeyring.from_file(filename)
    payload = {"access_token": "fixture secret", "refresh_token": "another fixture secret"}
    original = old.encrypt(payload, binding="connection:alice:github")
    assert b"fixture secret" not in original.ciphertext
    assert (
        rolling.decrypt(
            original.ciphertext, key_id=original.key_id, binding="connection:alice:github"
        )
        == payload
    )
    with pytest.raises(SecretUnavailableError):
        rolling.decrypt(
            original.ciphertext, key_id=original.key_id, binding="connection:bob:github"
        )
    rotated = rolling.rotate(
        original.ciphertext, key_id=original.key_id, binding="connection:alice:github"
    )
    assert rotated.key_id == "new"
    assert (
        FernetKeyring({"new": new_key}).decrypt(
            rotated.ciphertext, key_id=rotated.key_id, binding="connection:alice:github"
        )
        == payload
    )
    with pytest.raises(SecretUnavailableError):
        old.decrypt(rotated.ciphertext, key_id=rotated.key_id, binding="connection:alice:github")


def test_fernet_configuration_and_corrupted_ciphertext_fail_closed(tmp_path):
    with pytest.raises(ValueError, match="Invalid Fernet keyring"):
        FernetKeyring({})
    with pytest.raises(ValueError, match="Invalid Fernet keyring"):
        FernetKeyring({"unsafe name": Fernet.generate_key()})
    filename = tmp_path / "keyring.json"
    with pytest.raises(ValueError, match="Unable to load"):
        FernetKeyring.from_file(filename)
    filename.write_text('{"valid-id": 1}', encoding="utf-8")
    with pytest.raises(ValueError, match="encoded Fernet keys"):
        FernetKeyring.from_file(filename)
    filename.write_text('{"valid-id": "badly formatted"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid Fernet keyring"):
        FernetKeyring.from_file(filename)

    secret_key = Fernet.generate_key()
    ring = FernetKeyring({"current": secret_key})
    with pytest.raises(SecretUnavailableError):
        ring.decrypt(b"invalid ciphertext", key_id="current", binding="context")
    signed_wrong_format = Fernet(secret_key).encrypt(b'["not a secret envelope"]')
    with pytest.raises(SecretUnavailableError):
        ring.decrypt(signed_wrong_format, key_id="current", binding="context")


async def test_storage_requires_an_async_postgres_driver_and_external_keyring():
    assert postgres_url("postgresql+asyncpg://db/codemode") == "postgresql+asyncpg://db/codemode"
    with pytest.raises(ValueError, match="PostgreSQL database URL"):
        postgres_url("sqlite:///gateway")
    with pytest.raises(ValueError, match="asynchronous PostgreSQL driver"):
        postgres_url("postgresql+psycopg2://db/codemode")
    async with AsyncSession() as session:
        with pytest.raises(SecretUnavailableError, match="keyring is unavailable"):
            _ = Store(session).keyring


async def test_connections_reject_unsupported_methods(database):
    principal = await _principal(database)
    connector_id = f"fixture-{uuid4().hex[:12]}"
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)

    async with database.session() as session:
        session.add(
            Connection(
                principal_id=principal.id,
                connector_id=connector_id,
                enabled=False,
                status="connected",
                method="unsupported",
            )
        )
        with pytest.raises(IntegrityError, match="ck_connections_method"):
            await session.flush()
        await session.rollback()


async def test_oidc_state_is_encrypted_and_consumed_once(database):
    state = _digest(uuid4().hex)
    browser = _digest(uuid4().hex)
    purpose = "oidc-login"
    expires = datetime.now(UTC) + timedelta(minutes=5)
    async with database.transaction() as store:
        await store.add_oauth_attempt(state, browser, purpose, "fixture-verifier", None, expires)
    async with database.session() as session:
        ciphertext = await session.scalar(
            select(OAuthRecord.verifier_ciphertext).where(OAuthRecord.state_digest == state),
        )
        assert b"fixture-verifier" not in ciphertext
    async with database.transaction() as store:
        assert await store.consume_oauth_attempt(state, _digest("wrong browser"), purpose) is None

    async def consume():
        async with database.transaction() as store:
            return await store.consume_oauth_attempt(state, browser, purpose)

    results = await asyncio.gather(consume(), consume())
    assert [attempt.verifier for attempt in results if attempt] == ["fixture-verifier"]


async def test_personal_token_revocation_and_identity_suspension(database):
    alice = await _principal(database)
    bob = await _principal(database)
    expires = datetime.now(UTC) + timedelta(days=365, seconds=-1)
    handle, csrf = _digest(uuid4().hex), _digest(uuid4().hex)
    trusted_issuer, trusted_subject = "https://trusted-test.invalid", uuid4().hex
    async with database.transaction() as store:
        token, raw = await store.issue_mcp_token(alice.id, "CLI", expires)
        assert raw.encode() not in token.digest
        await store.create_session(alice.id, handle, csrf, expires)
        await store.upsert_trusted_mapping(trusted_issuer, trusted_subject, alice.id)
        with pytest.raises(ValueError, match="365 days"):
            await store.issue_mcp_token(alice.id, "too long", expires + timedelta(days=1))
    async with database.transaction() as store:
        assert (await store.verify_mcp_token(raw)).principal_id == alice.id
        assert await store.verify_mcp_token(raw[:-1] + ("A" if raw[-1] != "A" else "B")) is None
        assert await store.verify_mcp_token_id(alice.id, token.id)
        assert not await store.verify_mcp_token_id(bob.id, token.id)
        assert not await store.revoke_mcp_token(bob.id, token.id)
        assert (await store.get_session(handle)).csrf_digest == csrf
        assert (await store.find_trusted_principal(trusted_issuer, trusted_subject)).id == alice.id
        assert await store.revoke_mcp_token(alice.id, token.id)
        next_token, next_raw = await store.issue_mcp_token(alice.id, "IDE", expires)
    async with database.transaction() as store:
        assert await store.verify_mcp_token(raw) is None
        assert await store.set_principal_suspended(alice.id, True)  # noqa: FBT003
    async with database.transaction() as store:
        assert await store.get_session(handle) is None
        assert await store.verify_mcp_token(next_raw) is None
        assert await store.find_trusted_principal(trusted_issuer, trusted_subject) is None
        assert await store.set_principal_suspended(alice.id, False)  # noqa: FBT003
    async with database.transaction() as store:
        assert await store.get_session(handle) is None
        assert not await store.verify_mcp_token_id(alice.id, next_token.id)


async def test_portal_principal_mapping_session_and_audit_lifecycle(database):
    alice = await _principal(database)
    bob = await _principal(database)
    trusted_issuer, trusted_subject = "https://trusted-test.invalid", uuid4().hex
    active, expired, explicit_revoke = (_digest(uuid4().hex) for _ in range(3))
    future = datetime.now(UTC) + timedelta(hours=1)
    past = future - timedelta(hours=2)
    async with database.transaction() as store:
        changed = await store.upsert_principal(
            alice.issuer, alice.subject, display_name="Test Alice"
        )
        assert changed.id == alice.id
        assert not (await store.get_principal(alice.id)).is_admin
        assert (
            await store.find_principal(alice.issuer, alice.subject)
        ).display_name == "Test Alice"
        assert alice.id in {entry.id for entry in await store.list_principals()}
        assert not await store.set_principal_suspended(uuid4(), True)  # noqa: FBT003
        await store.upsert_trusted_mapping(trusted_issuer, trusted_subject, alice.id)
        await store.upsert_trusted_mapping(trusted_issuer, trusted_subject, bob.id)
        assert (await store.find_trusted_principal(trusted_issuer, trusted_subject)).id == bob.id
        assert trusted_subject in {entry.subject for entry in await store.list_trusted_mappings()}
        assert await store.delete_trusted_mapping(trusted_issuer, trusted_subject)
        assert not await store.delete_trusted_mapping(trusted_issuer, trusted_subject)
        await store.create_session(alice.id, active, active, future)
        await store.create_session(alice.id, expired, expired, past)
        await store.create_session(alice.id, explicit_revoke, explicit_revoke, future)
        assert await store.revoke_session(explicit_revoke)
        assert not await store.revoke_session(explicit_revoke)
        with pytest.raises(ValueError, match="active principal"):
            await store.create_session(uuid4(), active, active, future)
        with pytest.raises(ValueError, match="active principal"):
            await store.issue_mcp_token(uuid4(), "CLI", future)
        with pytest.raises(ValueError, match="label"):
            await store.issue_mcp_token(alice.id, "   ", future)
        assert await store.verify_mcp_token("unknown-format") is None
        assert await store.get_session(expired) is None
        await store.cleanup_auth_state()
        assert await store.get_session(active) is not None
        assert not await store.revoke_session(expired)
        with pytest.raises(ValueError, match="symbolic labels"):
            await store.audit(alice.id, "fixture-action", outcome="invalid details")
        await store.audit(alice.id, "fixture-action", target_principal_id=bob.id)
        assert any(
            item.principal_id == alice.id
            and item.target_principal_id == bob.id
            and item.action == "fixture-action"
            for item in await store.list_audit()
        )


async def test_local_roles_persist_across_oidc_refresh_and_protect_last_admin(database):
    alice = await _principal(database)
    bob = await _principal(database)
    async with database.transaction() as store:
        # Isolate the global first-administrator invariant within this test transaction.
        savepoint = await store.session.begin_nested()
        try:
            await store.session.execute(
                update(Principal).where(Principal.is_admin).values(is_admin=False)
            )
            with pytest.raises(AccountNotFoundError):
                await store.bootstrap_admin(alice.issuer, uuid4().hex)
            admin, changed = await store.bootstrap_admin(alice.issuer, alice.subject)
            assert admin.is_admin
            assert changed
            _, changed = await store.bootstrap_admin(alice.issuer, alice.subject)
            assert not changed
            with pytest.raises(AccountConflictError, match="already configured"):
                await store.bootstrap_admin(bob.issuer, bob.subject)
            with pytest.raises(AccountConflictError, match="At least one"):
                await store.set_principal_suspended(alice.id, suspended=True)
            with pytest.raises(AccountConflictError, match="your own"):
                await store.change_principal_role(alice.id, alice.id, "user")
            with pytest.raises(AccountConflictError, match="your own"):
                await store.set_principal_suspended(alice.id, suspended=True, actor_id=alice.id)
            with pytest.raises(AccountNotFoundError):
                await store.change_principal_role(alice.id, uuid4(), "admin")
            assert await store.change_principal_role(alice.id, bob.id, "admin")
            assert not await store.change_principal_role(alice.id, bob.id, "admin")
            assert await store.set_principal_suspended(bob.id, suspended=True, actor_id=alice.id)
            with pytest.raises(AccountForbiddenError):
                await store.change_principal_role(bob.id, alice.id, "user")
            refreshed = await store.upsert_principal(
                alice.issuer, alice.subject, display_name="Refreshed"
            )
            assert refreshed.is_admin
            assert refreshed.display_name == "Refreshed"
        finally:
            await savepoint.rollback()


@pytest.mark.parametrize("action", ["demote", "delete"])
async def test_administrator_race_revalidates_the_second_actor(database, action):
    alice = await _principal(database)
    bob = await _principal(database)
    ids = {alice.id, bob.id}
    async with database.transaction() as store:
        await store.session.execute(
            update(Principal).where(Principal.id.in_(ids)).values(is_admin=True)
        )

    async def change_account(actor, target):
        try:
            async with database.transaction() as store:
                if action == "demote":
                    return await store.change_principal_role(actor, target, "user")
                await store.delete_principal(actor, target)
                return True
        except AccountForbiddenError:
            return False

    try:
        changes = await asyncio.wait_for(
            asyncio.gather(change_account(alice.id, bob.id), change_account(bob.id, alice.id)),
            timeout=10,
        )
        assert sorted(changes) == [False, True]
    finally:
        async with database.transaction() as store:
            await store.session.execute(
                update(Principal).where(Principal.id.in_(ids)).values(is_admin=False)
            )


async def test_portal_role_deletes_account_and_cascades_personal_data(database):
    actor = await _principal(database)
    target = await _principal(database)
    connector_id = f"fixture-{uuid4().hex[:12]}"
    browser, state = (_digest(uuid4().hex) for _ in range(2))
    expiry = datetime.now(UTC) + timedelta(hours=1)
    async with database.transaction() as store:
        await store.session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
        await store.ensure_connector(connector_id)
        credential = await store.save_credential(
            target.id, connector_id, method="personal", secrets={"access_token": "fixture-value"}
        )
        await store.create_session(target.id, browser, browser, expiry)
        _, token = await store.issue_mcp_token(target.id, "Fixture token", expiry)
        await store.upsert_trusted_mapping(target.issuer, target.subject, target.id)
        await store.add_oauth_attempt(
            state,
            browser,
            "connector-oauth",
            "fixture-verifier",
            None,
            expiry,
            principal_id=target.id,
            connector_id=connector_id,
        )
        await store.audit(target.id, "fixture.before_delete", target_principal_id=target.id)
        with pytest.raises(AccountForbiddenError):
            await store.delete_principal(target.id, actor.id)
        with pytest.raises(AccountConflictError, match="your own"):
            await store.delete_principal(actor.id, actor.id)
        with pytest.raises(AccountNotFoundError):
            await store.delete_principal(actor.id, uuid4())
        await store.delete_principal(actor.id, target.id)
        assert await store.get_principal(target.id) is None
        assert await store.get_session(browser) is None
        assert await store.verify_mcp_token(token) is None
        assert await store.get_connection(target.id, connector_id) is None
        assert await store.session.get(ConnectionSecret, credential.id) is None
        assert await store.find_trusted_principal(target.issuer, target.subject) is None
        assert await store.session.get(OAuthRecord, state) is None
        event = next(
            evt for evt in await store.list_audit() if evt.action == "fixture.before_delete"
        )
        assert event.principal_id is None
        assert event.target_principal_id is None
        provisioned = await store.upsert_principal(target.issuer, target.subject)
        assert provisioned.id != target.id
        assert not provisioned.is_admin
        await store.session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=False)
        )


async def test_connector_status_projection_distinguishes_configured_and_enabled(database):
    key = uuid4().hex[:12]
    connector_id = f"fixture-{key}"
    async with database.transaction() as store:
        await store.upsert_connector(connector_id, enabled=True)
        people = {}
        for state in ("enabled", "disabled", "unconfigured", "reconnect", "suspended"):
            people[state] = await store.upsert_principal(
                "https://test-issuer.invalid",
                f"{key}-{state}",
                display_name=f"{key} {state}",
            )
        for state in ("enabled", "disabled", "reconnect", "suspended"):
            await store.save_credential(
                people[state].id,
                connector_id,
                method="shared" if state == "reconnect" else "personal",
                secrets={"access_token": "fixture-value"},
            )
        for state in ("enabled", "suspended"):
            assert await store.set_connection_enabled(people[state].id, connector_id, enabled=True)
        await store.set_principal_suspended(people["suspended"].id, suspended=True)
        rows, total, page = await store.connector_accounts_page(
            connector_id, key, 3, 10, personal=True, globally_enabled=True
        )
        assert total == 5
        assert page == 1
        assert {row.status: (row.configured, row.enabled) for row in rows} == {
            "enabled": (True, True),
            "disabled": (True, False),
            "unconfigured": (False, False),
            "reconnect": (False, False),
            "suspended": (True, False),
        }
        managed, _, _ = await store.connector_accounts_page(
            connector_id, key, 1, 10, personal=False, globally_enabled=False
        )
        assert all(row.configured and not row.enabled for row in managed)
        assert {row.status for row in managed} == {"unavailable", "suspended"}


async def test_shared_connector_account_projection_reads_explicit_opt_in(database):
    key = uuid4().hex[:12]
    connector_id = f"fixture-{key}"
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)
        people = {
            state: await store.upsert_principal(
                "https://test-issuer.invalid", f"{key}-{state}", display_name=f"{key} {state}"
            )
            for state in ("untouched", "paused", "enabled", "suspended")
        }
        for state in ("paused", "enabled", "suspended"):
            await store.set_shared_connection_enabled(people[state].id, connector_id, enabled=True)
        await store.set_shared_connection_enabled(people["paused"].id, connector_id, enabled=False)
        await store.set_principal_suspended(people["suspended"].id, suspended=True)

        rows, total, page = await store.connector_accounts_page(
            connector_id, key, 1, 10, personal=False, globally_enabled=True
        )
        assert (total, page) == (4, 1)
        assert all(row.configured for row in rows)
        assert {row.principal_id: (row.status, row.enabled) for row in rows} == {
            people["untouched"].id: ("disabled", False),
            people["paused"].id: ("disabled", False),
            people["enabled"].id: ("enabled", True),
            people["suspended"].id: ("suspended", False),
        }


async def test_oauth_attempt_stays_bound_to_owner_connector_and_purpose(database):
    alice = await _principal(database)
    bob = await _principal(database)
    connector_id = f"fixture-{uuid4().hex[:12]}"
    state, browser, nonce = (_digest(uuid4().hex) for _ in range(3))
    purpose = "connector-oauth"
    callback = "https://portal-test.invalid/oauth/callback"
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)
        await store.add_oauth_attempt(
            state,
            browser,
            purpose,
            "fixture-verifier",
            nonce,
            datetime.now(UTC) + timedelta(minutes=5),
            principal_id=alice.id,
            connector_id=connector_id,
            redirect_uri=callback,
        )
        for owner_id, connector, attempt_purpose in [
            (bob.id, connector_id, purpose),
            (alice.id, None, purpose),
            (alice.id, connector_id, "oidc-login"),
        ]:
            assert (
                await store.consume_oauth_attempt(
                    state, browser, attempt_purpose, principal_id=owner_id, connector_id=connector
                )
                is None
            )
        attempt = await store.consume_oauth_attempt(
            state, browser, purpose, principal_id=alice.id, connector_id=connector_id
        )
        assert attempt is not None
        assert attempt.nonce_digest == nonce
        assert attempt.redirect_uri == callback
        assert attempt.principal_id == alice.id
        assert attempt.connector_id == connector_id


async def test_scoped_connections_preserve_policy_and_reject_swapped_secrets(database):
    alice = await _principal(database)
    bob = await _principal(database)
    connector_id = f"fixture-{uuid4().hex[:12]}"
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)
        first = await store.save_credential(
            alice.id, connector_id, method="personal", secrets={"access_token": "fixture-alice"}
        )
        second = await store.save_credential(
            bob.id, connector_id, method="personal", secrets={"access_token": "fixture-bob"}
        )
        assert first.status == "connected"
        assert not first.enabled
        assert await store.set_connection_enabled(alice.id, connector_id, True)  # noqa: FBT003
        await store.upsert_connector(connector_id, enabled=False)
        await store.ensure_connector(connector_id)
        assert not (await store.get_connector(connector_id)).enabled
    async with database.transaction() as store:
        assert (await store.read_credential(bob.id, connector_id)).secrets == {
            "access_token": "fixture-bob",
        }
        locked = await store.read_credential(alice.id, connector_id, for_update=True)
        assert locked is not None
        assert "fixture-alice" not in repr(locked)
        renewed = await store.save_credential(
            alice.id,
            connector_id,
            method="personal",
            secrets={"access_token": "fixture-replacement"},
            expected_revision=locked.revision,
        )
        assert renewed.enabled
        with pytest.raises(RevisionConflictError):
            await store.save_credential(
                alice.id,
                connector_id,
                method="personal",
                secrets={"access_token": "fixture-stale"},
                expected_revision=renewed.revision - 1,
            )
    async with database.session() as session, session.begin():
        cipher = await session.get(ConnectionSecret, second.id)
        await session.execute(
            update(ConnectionSecret)
            .where(ConnectionSecret.connection_id == first.id)
            .values(ciphertext=cipher.ciphertext, key_id=cipher.key_id),
        )
    async with database.transaction() as store:
        assert await store.read_credential(uuid4(), connector_id) is None
        assert await store.read_credential(uuid4(), connector_id, for_update=True) is None
        with pytest.raises(SecretUnavailableError):
            await store.read_credential(alice.id, connector_id)
        assert await store.set_connection_enabled(alice.id, connector_id, False)  # noqa: FBT003
        assert await store.set_connection_status(alice.id, connector_id, "reconnect")
        assert not await store.set_connection_enabled(alice.id, connector_id, True)  # noqa: FBT003
        assert await store.delete_connection(alice.id, connector_id)
        assert await store.delete_connection(bob.id, connector_id)


async def test_mcp_database_role_reads_credentials_and_only_appends_audit(database, mcp_database):
    owner = await _principal(database)
    connector_id = f"fixture-{uuid4().hex[:12]}"
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)
        await store.save_credential(
            owner.id, connector_id, method="personal", secrets={"access_token": "fixture-token"}
        )
        token, raw = await store.issue_mcp_token(
            owner.id, "IDE", datetime.now(UTC) + timedelta(hours=1)
        )
    async with mcp_database.transaction() as store:
        verified = await store.verify_mcp_token(raw)
        assert verified is not None
        assert verified.token_id == token.id
        assert verified.scope == MCP_TOOL_SCOPE
        cred = await store.read_credential(owner.id, connector_id, method="personal")
        assert cred is not None
        await store.audit(owner.id, "connector.access", connector_id=connector_id)
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with mcp_database.transaction() as store:
            await store.set_connection_status(owner.id, connector_id, "reconnect")
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with mcp_database.session() as session, session.begin():
            await session.execute(
                update(ConnectionSecret)
                .where(ConnectionSecret.connection_id == cred.connection.id)
                .values(key_id="invalid"),
            )
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with mcp_database.transaction() as store:
            await store.set_connection_enabled(owner.id, connector_id, True)  # noqa: FBT003
    for table in ("mcp_tokens", "browser_sessions", "oauth_attempts"):
        async with mcp_database.session() as session:
            assert (
                await session.scalar(
                    text("SELECT has_table_privilege(current_user, :table, 'INSERT')"),
                    {"table": table},
                )
                is False
            )
    async with database.session() as session, session.begin():
        await session.execute(
            update(McpToken).where(McpToken.id == token.id).values(scope="codemode:restricted"),
        )
    async with mcp_database.transaction() as store:
        verified = await store.verify_mcp_token(raw)
        assert verified is not None
        assert verified.scope == "codemode:restricted"
        assert not await store.verify_mcp_token_id(owner.id, token.id)


@pytest.fixture
def personal_manifest():
    connector_id = f"fixture-{uuid4().hex[:12]}"
    source = Upstream.model_validate(
        {
            "id": connector_id,
            "url": "https://fixture.invalid/mcp",
            "namespace": connector_id,
            "auth": {"header": "X-Access-Token", "value": "{token}"},
            "allowed_tools": [{"name": "read"}],
        },
    )
    return Manifest(version=1, upstreams=(source,))


async def test_catalog_publishes_changes_with_optimistic_revisions_and_global_activation(
    database, mcp_database, personal_manifest
):
    profile = personal_manifest.upstreams[0]
    admin = PublishedCatalog(database, personal_manifest)
    runtime = PublishedCatalog(mcp_database, personal_manifest)
    async with database.transaction() as store:
        actor = await store.upsert_principal("https://test-issuer.invalid", uuid4().hex)
        await store.session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
        await store.ensure_connector(profile.id, enabled=False)
    await admin.bootstrap()
    initial = await runtime.current()
    assert profile.id in initial.sources
    assert initial.active_revision(profile.id) is None

    connector_id = f"managed-{uuid4().hex[:12]}"
    with pytest.raises(CatalogValidationError, match="start disabled"):
        await admin.create_connector(
            actor.id,
            profile.id,
            connector_id=connector_id,
            namespace=connector_id,
            label="Managed connector",
            allowed_tools=[{"name": "lookup_records"}],
            enabled=True,
        )
    created = await admin.create_connector(
        actor.id,
        profile.id,
        connector_id=connector_id,
        namespace=connector_id,
        label="Managed connector",
        allowed_tools=[{"regex": "lookup_.*"}],
    )
    assert not created.enabled
    assert (await runtime.current()).sources[connector_id].url == profile.url
    update_values = {
        "label": "Updated connector",
        "description": "Approved read-only endpoint",
        "tags": ("Internal",),
        "allowed_tools": [{"name": "lookup_records"}],
        "enabled": True,
    }
    updated = await admin.update_connector(
        actor.id, connector_id, expected_revision=created.revision, **update_values
    )
    assert updated.enabled
    assert updated.revision == created.revision + 1
    live = await runtime.current()
    assert live.active_revision(connector_id) == updated.revision
    assert live.sources[connector_id].allowed_tools[0].matches("lookup_records")
    assert live.sources[connector_id].tags == ("Internal",)
    with pytest.raises(CatalogConflictError, match="changed"):
        await admin.update_connector(
            actor.id, connector_id, expected_revision=created.revision, **update_values
        )
    with pytest.raises(CatalogConflictError, match="reserved"):
        await admin.create_connector(
            actor.id,
            profile.id,
            connector_id=f"conflict-{uuid4().hex[:12]}",
            namespace=connector_id,
            label="Conflicting connector",
            allowed_tools=[{"name": "lookup_records"}],
        )
    await admin.archive_connector(actor.id, connector_id, expected_revision=updated.revision)
    await admin.bootstrap()
    assert connector_id not in (await runtime.current()).sources
    assert next(item for item in await admin.admin_catalog() if item.id == connector_id).archived
    assert (await runtime.current()).active_revision(profile.id) is None


async def test_catalog_mutations_reject_unapproved_profiles_and_unknown_ids(
    database, personal_manifest
):
    (profile,) = personal_manifest.upstreams
    admin = PublishedCatalog(database, personal_manifest)
    actor = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )

    unsaved = f"missing-{uuid4().hex[:12]}"
    with pytest.raises(CatalogValidationError, match="profile is not approved"):
        await admin.create_connector(
            actor.id, "missing-profile", connector_id=unsaved, namespace=unsaved, label="Missing"
        )
    with pytest.raises(CatalogValidationError, match="Invalid connector metadata"):
        await admin.create_connector(
            actor.id,
            profile.id,
            connector_id=unsaved,
            namespace=unsaved,
            label="Invalid",
            allowed_tools=[{"regex": "["}],
        )
    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await admin.update_connector(
            actor.id,
            unsaved,
            expected_revision=1,
            label="Missing",
            description="",
            tags=(),
            allowed_tools=[{"name": "read"}],
            enabled=True,
        )
    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await admin.archive_connector(actor.id, unsaved, expected_revision=1)
    assert unsaved not in (await admin.current()).sources


async def test_custom_catalog_endpoint_uses_origin_and_preserves_its_icon(
    database, mcp_database, monkeypatch
):
    actor = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    manifest = Manifest(
        version=1, upstreams=(), custom_endpoint_origins=("https://tools.test:8443",)
    )
    portal = ConnectorService(database, manifest, persistent_catalog=True)
    runtime = PublishedCatalog(mcp_database, manifest)
    connector_id = f"custom-{uuid4().hex[:12]}"
    endpoint = "https://tools.test:8443/team/mcp"
    settings = {
        "connector_id": connector_id,
        "namespace": connector_id,
        "label": "Team tools",
        "allowed_tools": [{"name": "read"}],
    }
    with pytest.raises(CatalogEndpointError, match="server address is not approved"):
        await portal.create_connector(actor.id, endpoint="https://tools.test/team/mcp", **settings)
    created = await portal.create_connector(actor.id, endpoint=endpoint, icon="layers", **settings)
    assert created.profile_id == ""
    assert created.endpoint == endpoint
    assert created.icon == "layers"
    assert not created.enabled
    updated = await portal.update_connector(
        actor.id,
        connector_id,
        expected_revision=created.revision,
        label="Team toolset",
        description="",
        tags=(),
        allowed_tools=[{"name": "read"}],
        enabled=True,
    )
    assert updated.icon == "layers"
    source = (await runtime.current()).sources[connector_id]
    assert source.url == endpoint
    assert source.credential_mode == "anonymous"
    assert not source.required
    card = next(item for item in await portal.list_connectors(actor.id) if item.id == connector_id)
    assert card.icon == "layers"
    assert not card.enabled
    upstream = AsyncMock(return_value=())
    monkeypatch.setattr(portal, "_list_upstream_tools", upstream)
    assert (await portal.test_catalog_connector(actor.id, connector_id)).status == "ready"
    upstream.assert_awaited_once_with(source, None)
    changed = await portal.update_connector(
        actor.id,
        connector_id,
        expected_revision=updated.revision,
        label=updated.label,
        description=updated.description,
        tags=updated.tags,
        allowed_tools=updated.allowed_tools,
        enabled=updated.enabled,
        icon=None,
    )
    assert changed.icon is None
    assert (await runtime.current()).sources[connector_id].icon is None


async def test_custom_endpoint_origin_and_immutable_database_column_are_enforced(
    database, mcp_database, personal_manifest, monkeypatch
):
    actor = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    manifest = personal_manifest.model_copy(
        update={"custom_endpoint_origins": ("https://tools.test",)}
    )
    portal = PublishedCatalog(database, manifest)
    connector_id = f"custom-{uuid4().hex[:12]}"
    await portal.create_connector(
        actor.id,
        connector_id=connector_id,
        namespace=connector_id,
        endpoint="https://tools.test/mcp",
        label="Team tools",
        allowed_tools=[{"name": "read"}],
    )
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with database.session() as session, session.begin():
            await session.execute(
                update(CatalogDefinition)
                .where(CatalogDefinition.connector_id == connector_id)
                .values(custom_endpoint="https://other.test/mcp")
            )
    revoked = ConnectorService(database, personal_manifest, persistent_catalog=True)
    runtime = PublishedCatalog(mcp_database, personal_manifest)
    assert connector_id not in (await runtime.current()).sources
    upstream = AsyncMock()
    monkeypatch.setattr(revoked, "_list_upstream_tools", upstream)
    with pytest.raises(CatalogNotFoundError):
        await revoked.test_catalog_connector(actor.id, connector_id)
    upstream.assert_not_awaited()


async def test_exact_endpoint_selects_only_the_matching_approved_transport(
    database, mcp_database, personal_manifest
):
    actor = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    profile = personal_manifest.upstreams[0]
    portal = PublishedCatalog(database, personal_manifest)
    connector_id = f"typed-{uuid4().hex[:12]}"
    settings = {
        "connector_id": connector_id,
        "namespace": connector_id,
        "label": "Managed connector",
        "allowed_tools": [{"name": "read"}],
    }
    with pytest.raises(CatalogEndpointError, match="does not match"):
        await portal.create_connector(
            actor.id, profile.id, endpoint="https://other.test/mcp", **settings
        )
    created = await portal.create_connector(actor.id, endpoint=f" {profile.url} ", **settings)
    assert created.profile_id == profile.id
    assert created.endpoint == profile.url
    runtime = PublishedCatalog(mcp_database, personal_manifest)
    assert (await runtime.current()).sources[connector_id].auth == profile.auth

    other = profile.model_copy(update={"id": "another", "namespace": "another", "auth": None})
    shared = Manifest(version=1, upstreams=(profile, other))
    portal = PublishedCatalog(database, shared)
    next_id = f"typed-{uuid4().hex[:12]}"
    settings = settings | {"connector_id": next_id, "namespace": next_id}
    with pytest.raises(CatalogEndpointError, match="Choose a connection profile"):
        await portal.create_connector(actor.id, endpoint=profile.url, **settings)
    await portal.create_connector(actor.id, other.id, endpoint=profile.url, **settings)
    assert (await PublishedCatalog(mcp_database, shared).current()).sources[next_id].auth is None


async def test_catalog_managed_credentials_are_scoped_encrypted_and_replaceable(
    database, mcp_database
):
    actor = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    manifest = Manifest(
        version=1,
        upstreams=(),
        custom_endpoint_origins=("https://tools.test",),
        oauth_token_origins=("https://login.test",),
    )
    portal = PublishedCatalog(database, manifest)
    connector_id = f"managed-{uuid4().hex[:12]}"
    config = {
        "label": "Managed tools",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    identity = {
        "connector_id": connector_id,
        "namespace": connector_id,
        "endpoint": "https://tools.test/mcp",
    }
    rejected_url = "https://other.test/token"
    approved_url = "https://login.test/token"
    first_value = "fixture-private-value"
    second_value = "replacement"
    invalid = WebAuthPolicy(method="oauth", scope="shared", token_url=rejected_url)
    policy = WebAuthPolicy(method="oauth", scope="shared", token_url=approved_url)
    material = CredentialInput(client_id="example-app", client_secret=first_value)
    with pytest.raises(CatalogAuthenticationError, match="OAuth endpoint origin is not approved"):
        await portal.create_connector(
            actor.id, authentication=invalid, credentials=material, **identity, **config
        )
    with pytest.raises(CatalogAuthenticationError, match="shared MCP credentials"):
        await portal.create_connector(actor.id, authentication=policy, **identity, **config)
    draft = await portal.create_connector(
        actor.id, authentication=policy, credentials=material, **identity, **config
    )
    assert draft.authentication == policy
    assert first_value not in repr(draft)
    async with mcp_database.transaction() as store:
        row = await store.session.get(CatalogSecret, connector_id)
        assert row is not None
        assert first_value.encode() not in row.ciphertext
        assert await store.read_catalog_credentials(connector_id) == {
            "client_id": "example-app",
            "client_secret": first_value,
        }
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with mcp_database.transaction() as store:
            await store.save_catalog_credentials(connector_id, {"token": "unauthorized"})
    updated = await portal.update_connector(
        actor.id,
        connector_id,
        expected_revision=draft.revision,
        enabled=True,
        credentials=CredentialInput(client_id="example-app", client_secret=second_value),
        **config,
    )
    assert updated.revision == draft.revision + 1
    runtime = PublishedCatalog(mcp_database, manifest)
    assert (await runtime.current()).sources[connector_id].credential_mode == "configured"
    async with mcp_database.transaction() as store:
        assert await store.read_catalog_credentials(connector_id) == {
            "client_id": "example-app",
            "client_secret": second_value,
        }
    revoked = PublishedCatalog(
        mcp_database, manifest.model_copy(update={"oauth_token_origins": ()})
    )
    assert connector_id not in (await revoked.current()).sources
    await portal.delete_connector(actor.id, connector_id, expected_revision=updated.revision)
    async with mcp_database.transaction() as store:
        assert await store.session.get(CatalogSecret, connector_id) is None


async def test_shared_mtls_edit_replaces_certificates_only_with_explicit_upload(
    database, admin_private_catalog
):
    catalog, _, administrator, _, base = admin_private_catalog
    connector_id = f"shared-mtls-{uuid4().hex[:12]}"
    previous = {"certificate": "fixture-old-certificate", "private_key": "fixture-old-key"}
    entry = await catalog.create_connector(
        administrator.id,
        connector_id=connector_id,
        namespace=connector_id,
        endpoint="https://tools.test/shared",
        authentication=WebAuthPolicy(method="mtls", scope="shared"),
        credentials=CredentialInput(**previous),
        **base,
    )
    changes = base | {
        "description": "Reviewed shared connector",
        "expected_revision": entry.revision,
        "enabled": False,
    }
    with pytest.raises(CatalogAccessResetRequired):
        await catalog.update_connector(administrator.id, connector_id, **changes)
    with pytest.raises(CatalogAuthenticationError, match="new shared MCP credentials"):
        await catalog.update_connector(administrator.id, connector_id, reset_access=True, **changes)
    async with database.transaction() as store:
        assert await store.read_catalog_credentials(connector_id) == previous

    replacement = {"certificate": "fixture-new-certificate", "private_key": "fixture-new-key"}
    await catalog.update_connector(
        administrator.id,
        connector_id,
        reset_access=True,
        credentials=CredentialInput(**replacement),
        **changes,
    )
    async with database.transaction() as store:
        assert await store.read_catalog_credentials(connector_id) == replacement


async def test_catalog_endpoint_change_rebinds_access_atomically(database, mcp_database):
    actor, user = await asyncio.gather(_principal(database), _principal(database))
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    portal = PublishedCatalog(database, manifest)
    runtime = PublishedCatalog(mcp_database, manifest)
    connector_id = f"rebind-{uuid4().hex[:12]}"
    shared = WebAuthPolicy(method="bearer", scope="shared")
    first_value, second_value = "fixture-old-token", "fixture-new-token"
    settings = {
        "label": "Managed tools",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    entry = await portal.create_connector(
        actor.id,
        connector_id=connector_id,
        namespace=connector_id,
        endpoint="https://tools.test/previous",
        authentication=shared,
        credentials=CredentialInput(token=first_value),
        **settings,
    )
    async with database.transaction() as store:
        previous = await store.session.get(CatalogDefinition, connector_id)
        old_identity = previous.profile_identity
        saved = await store.save_credential(
            user.id,
            connector_id,
            method="personal",
            secrets={"access_token": "fixture-user-token"},
        )
        await store.add_oauth_attempt(
            state := _digest(uuid4().hex),
            _digest("fixture-browser"),
            "connector-oauth",
            "fixture-verifier",
            None,
            datetime.now(UTC) + timedelta(minutes=5),
            principal_id=user.id,
            connector_id=connector_id,
        )

    change = CatalogConnectionChange(
        "https://tools.test/current", authentication=shared, use_deployment_profile=False
    )
    inputs = {
        **settings,
        "expected_revision": entry.revision,
        "enabled": True,
        "connection": change,
    }
    with pytest.raises(CatalogAccessResetRequired, match="Confirm"):
        await portal.update_connector(actor.id, connector_id, **inputs)
    with pytest.raises(CatalogAuthenticationError, match="new shared MCP credentials"):
        await portal.update_connector(actor.id, connector_id, reset_access=True, **inputs)
    async with mcp_database.transaction() as store:
        assert await store.read_catalog_credentials(
            connector_id, expected_identity=old_identity
        ) == {
            "token": first_value,
        }
        assert await store.get_connection(user.id, connector_id) is not None

    updated = await portal.update_connector(
        actor.id,
        connector_id,
        reset_access=True,
        credentials=CredentialInput(token=second_value),
        **inputs,
    )
    assert updated.id == connector_id
    assert updated.endpoint == change.endpoint
    assert updated.revision == entry.revision + 1
    assert (await runtime.current()).sources[connector_id].url == change.endpoint
    async with mcp_database.transaction() as store:
        assert (
            await store.read_catalog_credentials(connector_id, expected_identity=old_identity)
            is None
        )
        assert await store.read_catalog_credentials(connector_id) == {"token": second_value}
        assert await store.get_connection(user.id, connector_id) is None
        assert await store.session.get(ConnectionSecret, saved.id) is None
    async with database.transaction() as store:
        assert await store.session.get(OAuthRecord, state) is None
        assert await store.session.get(CatalogImportRecord, connector_id) is not None
    with pytest.raises(CatalogConflictError, match="changed"):
        await portal.update_connector(actor.id, connector_id, **inputs)


async def test_catalog_identifier_and_namespace_have_different_access_effects(database):
    actor, user = await asyncio.gather(_principal(database), _principal(database))
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    portal = PublishedCatalog(database, manifest)
    first_id, second_id = (f"identity-{uuid4().hex[:12]}" for _ in range(2))
    desired_id = f"identity-{uuid4().hex[:22]}"
    settings = {
        "label": "Managed tools",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    endpoint = "https://tools.test/mcp"
    entry = await portal.create_connector(
        actor.id, connector_id=first_id, namespace=first_id, endpoint=endpoint, **settings
    )
    await portal.create_connector(
        actor.id, connector_id=second_id, namespace=second_id, endpoint=endpoint, **settings
    )
    async with database.transaction() as store:
        await store.set_shared_connection_enabled(user.id, first_id, enabled=True)

    with pytest.raises(CatalogIdentifierConflictError, match="reserved"):
        await portal.update_connector(
            actor.id,
            first_id,
            expected_revision=entry.revision,
            namespace=second_id,
            enabled=True,
            **settings,
        )
    namespace_change = await portal.update_connector(
        actor.id,
        first_id,
        expected_revision=entry.revision,
        namespace=desired_id,
        enabled=True,
        **settings,
    )
    assert namespace_change.namespace == desired_id
    async with database.transaction() as store:
        assert (await store.get_connection(user.id, first_id)).enabled

    with pytest.raises(CatalogIdentifierConflictError, match="reserved"):
        await portal.update_connector(
            actor.id,
            first_id,
            expected_revision=namespace_change.revision,
            new_connector_id=second_id,
            reset_access=True,
            enabled=True,
            **settings,
        )
    renamed = await portal.update_connector(
        actor.id,
        first_id,
        expected_revision=namespace_change.revision,
        new_connector_id=desired_id,
        reset_access=True,
        enabled=True,
        **settings,
    )
    assert renamed.id == desired_id
    assert renamed.revision == namespace_change.revision + 1
    assert first_id not in (await portal.current()).sources
    async with database.transaction() as store:
        assert await store.session.get(CatalogImportRecord, first_id) is not None
        assert await store.get_connection(user.id, desired_id) is None
    with pytest.raises(CatalogIdentifierConflictError, match="reserved"):
        await portal.create_connector(
            actor.id, connector_id=first_id, namespace=first_id, endpoint=endpoint, **settings
        )


async def test_private_catalog_recovers_revoked_endpoint_without_transferring_ownership(database):
    owner, other = await asyncio.gather(_principal(database), _principal(database))
    initial = Manifest(version=1, upstreams=(), custom_endpoint_origins=("http://private.test",))
    portal = PublishedCatalog(database, initial)
    metadata = {
        "label": "Private tools",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    entry = await portal.create_private_connector(
        owner.id, endpoint="http://private.test/mcp", **metadata
    )
    approved = initial.model_copy(update={"custom_endpoint_origins": ("https://replacement.test",)})
    revised = PublishedCatalog(database, approved)
    assert entry.id not in (await revised.current()).sources
    endpoint = "https://replacement.test/mcp"
    allowed = CatalogConnectionChange(
        endpoint,
        authentication=WebAuthPolicy(method="mtls", scope="personal"),
        use_deployment_profile=False,
    )
    with pytest.raises(CatalogNotFoundError, match="not found"):
        await revised.update_private_connector(
            other.id,
            entry.id,
            expected_revision=entry.revision,
            connection=allowed,
            reset_access=True,
            **metadata,
        )
    with pytest.raises(CatalogAuthenticationError, match="only use personal credentials"):
        await revised.update_private_connector(
            owner.id,
            entry.id,
            expected_revision=entry.revision,
            connection=CatalogConnectionChange(endpoint),
            reset_access=True,
            **metadata,
        )
    update = await revised.update_private_connector(
        owner.id,
        entry.id,
        expected_revision=entry.revision,
        connection=allowed,
        reset_access=True,
        **metadata,
    )
    assert update.endpoint == allowed.endpoint
    assert update.namespace == entry.namespace
    assert update.authentication == allowed.authentication
    assert await revised.private_catalog(other.id) == ()
    assert (await revised.current()).sources[entry.id].owner_id == owner.id


async def test_personal_credential_io_stays_bound_during_a_rebind(
    database, mcp_database, monkeypatch
):
    owner = await _principal(database)
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    portal = ConnectorService(database, manifest, persistent_catalog=True)
    gateway = ConnectorService(mcp_database, manifest, persistent_catalog=True)
    policy = WebAuthPolicy(method="bearer", scope="personal")
    metadata = {
        "label": "Personal tools",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    entry = await portal.create_private_connector(
        owner.id, endpoint="https://tools.test/old", authentication=policy, **metadata
    )
    stale_source = (await portal.current()).sources[entry.id]
    approved_tools = (SimpleNamespace(name=f"{entry.namespace}___read"),)

    async def probe_then_rebind(_source, _material):
        await portal.update_private_connector(
            owner.id,
            entry.id,
            expected_revision=entry.revision,
            connection=CatalogConnectionChange(
                endpoint="https://tools.test/new",
                authentication=policy,
                use_deployment_profile=False,
            ),
            reset_access=True,
            **metadata,
        )
        return approved_tools

    initial_fixture = "fixture-old-access"
    monkeypatch.setattr(portal, "_list_managed_tools", probe_then_rebind)
    with pytest.raises(ConnectorError, match="connector changed"):
        await portal.set_credentials(owner.id, entry.id, CredentialInput(token=initial_fixture))
    async with mcp_database.transaction() as store:
        assert await store.read_credential(owner.id, entry.id) is None

    new_fixture = "fixture-current-access"
    monkeypatch.setattr(portal, "_list_managed_tools", AsyncMock(return_value=approved_tools))
    await portal.set_credentials(owner.id, entry.id, CredentialInput(token=new_fixture))
    await portal.set_enabled(owner.id, entry.id, enabled=True)
    current = await gateway.credential(owner.id, entry.id)
    assert current.material == {"token": new_fixture}
    monkeypatch.setattr(gateway, "_source", AsyncMock(return_value=stale_source))
    with pytest.raises(ConnectorError, match="Save a new token"):
        await gateway.credential(owner.id, entry.id)
    outbound_probe = AsyncMock()
    monkeypatch.setattr(gateway, "_list_managed_tools", outbound_probe)
    monkeypatch.setattr(gateway, "_read_credential", AsyncMock(return_value=current))
    assert (await gateway.list_tools(owner.id, entry.id)).status == "inactive"
    outbound_probe.assert_not_awaited()


async def test_mtls_setup_cannot_restore_certificates_after_catalog_reset(database, monkeypatch):
    owner = await _principal(database)
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    portal = ConnectorService(database, manifest, persistent_catalog=True)
    policy = WebAuthPolicy(method="mtls", scope="personal")
    settings = {
        "label": "Personal tools",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    entry = await portal.create_private_connector(
        owner.id, endpoint="https://tools.test/mcp", authentication=policy, **settings
    )
    approved_tools = (SimpleNamespace(name=f"{entry.namespace}___read"),)

    async def probe_then_reset(_source, _material):
        async with database.transaction() as store:
            assert await store.get_connection(owner.id, entry.id) is None
        revised = await portal.update_private_connector(
            owner.id,
            entry.id,
            expected_revision=entry.revision,
            reset_access=True,
            **(settings | {"description": "Revised server settings"}),
        )
        assert revised.endpoint == entry.endpoint
        assert revised.authentication == entry.authentication
        return approved_tools

    monkeypatch.setattr(portal, "_list_managed_tools", probe_then_reset)
    stale = CredentialInput(certificate="fixture-old-client", private_key="fixture-old-key")
    with pytest.raises(ConnectorError, match="connector changed"):
        await portal.set_credentials(owner.id, entry.id, stale)
    async with database.transaction() as store:
        assert await store.get_connection(owner.id, entry.id) is None
        assert await store.read_credential(owner.id, entry.id) is None

    monkeypatch.setattr(portal, "_list_managed_tools", AsyncMock(return_value=approved_tools))
    fresh = CredentialInput(certificate="fixture-new-client", private_key="fixture-new-key")
    await portal.set_credentials(owner.id, entry.id, fresh)
    async with database.transaction() as store:
        credential = await store.read_credential(owner.id, entry.id)
        assert credential is not None
        assert credential.secrets["certificate"] == "fixture-new-client"
        assert not credential.connection.enabled


@pytest.mark.parametrize("method", [None, "bearer"])
async def test_private_service_requires_owner_and_account_activation(
    database, mcp_database, monkeypatch, method
):
    owner = await _principal(database)
    other = await _principal(database)
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    portal = ConnectorService(database, manifest, persistent_catalog=True)
    gateway = ConnectorService(mcp_database, manifest, persistent_catalog=True)
    authentication = WebAuthPolicy(method=method, scope="personal") if method else None
    entry = await portal.create_private_connector(
        owner.id,
        endpoint="https://tools.test/mcp",
        label="Private tools",
        allowed_tools=[{"name": "read"}],
        authentication=authentication,
    )
    remote = FastMCP("Private demo upstream")

    @remote.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False))
    def read() -> str:
        return "ok"

    available = True

    def mock_connect(*_args, **_kwargs):
        if not available:
            raise RuntimeError("Private fixture unavailable")
        return Client(remote)

    monkeypatch.setattr("code_mode_gateway.upstreams.personal.connect", mock_connect)
    assert (await portal.test_private_connector(owner.id, entry.id)).status == (
        "personal" if method else "ready"
    )
    assert await gateway.available(owner.id) == {}
    with pytest.raises(ConnectorError, match=r"inactive|new token"):
        await gateway.credential(owner.id, entry.id)
    with pytest.raises(CatalogNotFoundError, match="not found"):
        await portal.test_private_connector(other.id, entry.id)
    if method:
        with pytest.raises(ConnectorError, match="required"):
            await portal.set_credentials(owner.id, entry.id, CredentialInput())
        fixture_value = "fixture-private-bearer"
        await portal.set_credentials(owner.id, entry.id, CredentialInput(token=fixture_value))
    await portal.set_enabled(owner.id, entry.id, enabled=True)
    credential = await gateway.credential(owner.id, entry.id)
    assert await gateway.is_current(owner.id, entry.id, credential)
    assert not await gateway.is_current(other.id, entry.id, credential)
    assert (await portal.test_private_connector(owner.id, entry.id)).status == "ready"
    assert (await portal.list_tools(owner.id, entry.id)).status == "ready"
    if method:
        assert await portal.test(owner.id, entry.id)
    available = False
    assert (await portal.test_private_connector(owner.id, entry.id)).status == "unavailable"
    await portal.set_enabled(owner.id, entry.id, enabled=False)
    assert not await gateway.is_current(owner.id, entry.id, credential)


async def test_private_catalog_limits_management_to_owner_and_reserves_unique_names(
    database, mcp_database
):
    owner, other, administrator = await asyncio.gather(*(_principal(database) for _ in range(3)))
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == administrator.id).values(is_admin=True)
        )
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    portal = PublishedCatalog(database, manifest)
    runtime = PublishedCatalog(mcp_database, manifest)
    endpoint = "https://tools.test/mcp"
    metadata = {
        "label": "Personal toolkit",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    configured = WebAuthPolicy(method="bearer", scope="shared")
    with pytest.raises(CatalogAuthenticationError, match="only use personal credentials"):
        await portal.create_private_connector(
            owner.id, endpoint=endpoint, authentication=configured, **metadata
        )
    with pytest.raises(CatalogEndpointError, match="server address is not approved"):
        await portal.create_private_connector(
            owner.id, endpoint="https://other.test/mcp", **metadata
        )

    first, second = await asyncio.gather(
        portal.create_private_connector(owner.id, endpoint=endpoint, **metadata),
        portal.create_private_connector(other.id, endpoint=endpoint, **metadata),
    )
    assert first.id != second.id
    assert first.namespace != second.namespace
    assert {first.id, second.id}.isdisjoint(item.id for item in await portal.admin_catalog())
    assert await portal.private_catalog(owner.id) == (first,)
    assert await portal.private_catalog(other.id) == (second,)
    assert await portal.private_catalog(administrator.id) == ()
    source = (await runtime.current()).sources[first.id]
    assert source.owner_id == owner.id
    assert source.is_user_scoped
    assert not source.required
    async with database.transaction() as store:
        assert await store.get_connection(owner.id, first.id) is None
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with database.session() as session, session.begin():
            await session.execute(
                update(Connector).where(Connector.id == first.id).values(owner_id=other.id)
            )
    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await portal.delete_connector(administrator.id, first.id, expected_revision=first.revision)
    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await portal.update_private_connector(
            other.id, first.id, expected_revision=first.revision, **metadata
        )
    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await portal.delete_private_connector(other.id, first.id, expected_revision=first.revision)

    updated = await portal.update_private_connector(
        owner.id, first.id, expected_revision=first.revision, icon="terminal", **metadata
    )
    assert updated.icon == "terminal"
    with pytest.raises(CatalogConflictError, match="changed"):
        await portal.delete_private_connector(owner.id, first.id, expected_revision=first.revision)
    await portal.delete_private_connector(owner.id, first.id, expected_revision=updated.revision)
    assert first.id not in (await runtime.current()).sources


async def test_admin_user_catalog_projects_owner_metadata_and_activation(database):
    owner, other = await asyncio.gather(_principal(database), _principal(database))
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal)
            .where(Principal.id == owner.id)
            .values(display_name="Fixture Owner", email="owner@example.test")
        )
        await session.execute(
            update(Principal).where(Principal.id == other.id).values(is_admin=True)
        )
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    catalog = PublishedCatalog(database, manifest)
    details = {
        "endpoint": "https://tools.test/mcp",
        "allowed_tools": [{"name": "read"}],
    }
    shared_id = f"shared-{uuid4().hex[:12]}"
    await catalog.create_connector(
        other.id, connector_id=shared_id, namespace=shared_id, label="Shared toolkit", **details
    )
    private = await catalog.create_private_connector(
        owner.id, label="Personal toolkit", icon="terminal", tags=("operations",), **details
    )
    bearer = await catalog.create_private_connector(
        other.id,
        label="Bearer project",
        authentication=WebAuthPolicy(method="bearer", scope="personal"),
        **details,
    )
    async with database.transaction() as store:
        # A connection belonging to a different account must not activate this MCP.
        await store.set_shared_connection_enabled(other.id, private.id, enabled=True)
        await store.save_credential(
            other.id, bearer.id, method="personal", secrets={"token": "fixture"}
        )
        await store.set_connection_enabled(other.id, bearer.id, enabled=True, method="personal")

        rows = await store.user_catalog_entries()
        entries = {row["id"]: dict(row) for row in rows}
        assert shared_id not in entries
        assert entries[private.id] == {
            "id": private.id,
            "label": "Personal toolkit",
            "description": "",
            "tags": ["operations"],
            "icon": "terminal",
            "archived": False,
            "enabled": False,
            "owner_id": owner.id,
            "owner_name": "Fixture Owner",
            "owner_email": "owner@example.test",
        }
        assert entries[bearer.id]["enabled"] is True
        assert entries[bearer.id]["owner_name"] is None

        await store.set_shared_connection_enabled(owner.id, private.id, enabled=True)
        active = {row["id"]: row["enabled"] for row in await store.user_catalog_entries()}
        assert active[private.id] is True


@pytest.fixture
async def admin_private_catalog(database, request):
    owner, administrator = await asyncio.gather(_principal(database), _principal(database))
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == administrator.id).values(is_admin=True)
        )
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    catalog = PublishedCatalog(database, manifest)
    policy = WebAuthPolicy(method=getattr(request, "param", "bearer"), scope="personal")
    base = {
        "label": "Personal toolkit",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    entry = await catalog.create_private_connector(
        owner.id, endpoint="https://tools.test/mcp", authentication=policy, **base
    )
    return catalog, owner, administrator, entry, base


async def test_admin_can_update_private_catalog_settings_without_transferring_ownership(
    database, admin_private_catalog
):
    catalog, owner, administrator, entry, base = admin_private_catalog
    shared_id = f"shared-{uuid4().hex[:12]}"
    await catalog.create_connector(
        administrator.id,
        connector_id=shared_id,
        namespace=shared_id,
        endpoint=entry.endpoint,
        **base,
    )
    inputs = base | {"expected_revision": entry.revision, "as_administrator": True}

    assert await catalog.admin_user_connector(administrator.id, entry.id) == entry
    with pytest.raises(AccountForbiddenError):
        await catalog.admin_user_connector(owner.id, entry.id)
    with pytest.raises(AccountForbiddenError):
        await catalog.update_private_connector(owner.id, entry.id, **inputs)
    with pytest.raises(CatalogNotFoundError):
        await catalog.admin_user_connector(administrator.id, shared_id)
    with pytest.raises(CatalogNotFoundError):
        await catalog.update_private_connector(administrator.id, shared_id, **inputs)

    async with database.transaction() as store:
        credential = await store.save_credential(
            owner.id, entry.id, method="personal", secrets={"token": "fixture"}
        )
        await store.set_connection_enabled(owner.id, entry.id, enabled=True, method="personal")
    inputs["label"] = "Reviewed toolkit"
    updated = await catalog.update_private_connector(administrator.id, entry.id, **inputs)
    assert updated.label == inputs["label"]
    assert updated.revision == entry.revision + 1
    async with database.transaction() as store:
        assert (await store.get_connector(entry.id)).owner_id == owner.id
        assert (await store.get_connection(owner.id, entry.id)).enabled
    with pytest.raises(CatalogConflictError, match="changed"):
        await catalog.update_private_connector(administrator.id, entry.id, **inputs)

    inputs["expected_revision"] = updated.revision
    change = CatalogConnectionChange(
        endpoint="https://tools.test/rebound",
        authentication=entry.authentication,
        use_deployment_profile=False,
    )
    with pytest.raises(CatalogAccessResetRequired):
        await catalog.update_private_connector(
            administrator.id, entry.id, connection=change, **inputs
        )
    assert await catalog.admin_user_connector(administrator.id, entry.id) == updated
    rebound = await catalog.update_private_connector(
        administrator.id, entry.id, connection=change, reset_access=True, **inputs
    )
    assert rebound.id == entry.id
    assert rebound.endpoint == change.endpoint
    assert await catalog.private_catalog(owner.id) == (rebound,)
    async with database.transaction() as store:
        assert (await store.get_connector(entry.id)).owner_id == owner.id
        assert await store.get_connection(owner.id, entry.id) is None
        assert await store.session.get(ConnectionSecret, credential.id) is None
        events = await store.session.execute(
            select(AuditEvent.principal_id, AuditEvent.target_principal_id).where(
                AuditEvent.action == "admin.private.catalog.update",
                AuditEvent.connector_id == entry.id,
            )
        )
        assert events.all() == [(administrator.id, owner.id)] * 2


async def test_admin_can_edit_suspended_owners_private_catalog(database, admin_private_catalog):
    catalog, owner, administrator, entry, base = admin_private_catalog
    async with database.transaction() as store:
        await store.save_credential(
            owner.id, entry.id, method="personal", secrets={"token": "fixture"}
        )
        await store.set_connection_enabled(owner.id, entry.id, enabled=True, method="personal")
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == owner.id).values(suspended_at=datetime.now(UTC))
        )
    inputs = base | {"expected_revision": entry.revision, "label": "Suspended owner toolkit"}
    with pytest.raises(CatalogNotFoundError, match="Account not found"):
        await catalog.update_private_connector(owner.id, entry.id, **inputs)
    edited = await catalog.update_private_connector(
        administrator.id, entry.id, as_administrator=True, **inputs
    )
    assert edited.label == inputs["label"]
    async with database.transaction() as store:
        view = next(row for row in await store.user_catalog_entries() if row["id"] == entry.id)
        assert view["enabled"] is False


@pytest.mark.parametrize("admin_private_catalog", ["mtls"], indirect=True)
async def test_admin_edit_deletes_private_mtls_certificates(database, admin_private_catalog):
    catalog, owner, administrator, entry, base = admin_private_catalog
    certificates = {
        "authentication_method": "mtls",
        "certificate": "fixture-client-certificate",
        "private_key": "fixture-client-key",
        "ca_certificate": "fixture-ca-certificate",
    }
    async with database.transaction() as store:
        connection = await store.save_credential(
            owner.id, entry.id, method="personal", secrets=certificates
        )
        await store.set_connection_enabled(owner.id, entry.id, enabled=True, method="personal")

    unchanged = await catalog.update_private_connector(
        administrator.id, entry.id, as_administrator=True, expected_revision=entry.revision, **base
    )
    changes = base | {
        "description": "Reviewed private connector",
        "expected_revision": unchanged.revision,
        "as_administrator": True,
    }
    with pytest.raises(CatalogAccessResetRequired):
        await catalog.update_private_connector(administrator.id, entry.id, **changes)
    async with database.transaction() as store:
        saved = await store.read_credential(owner.id, entry.id, method="personal")
        assert saved is not None
        assert saved.secrets == certificates
        assert saved.connection.enabled

    updated = await catalog.update_private_connector(
        administrator.id, entry.id, reset_access=True, **changes
    )
    assert updated.description == changes["description"]
    assert updated.authentication == entry.authentication
    assert updated.endpoint == entry.endpoint
    async with database.transaction() as store:
        assert (await store.get_connector(entry.id)).owner_id == owner.id
        assert await store.session.get(ConnectionSecret, connection.id) is None
        assert await store.get_connection(owner.id, entry.id) is None


async def test_deleting_private_mcp_owner_cascades_to_its_credentials(database):
    owner, operator = await asyncio.gather(_principal(database), _principal(database))
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == operator.id).values(is_admin=True)
        )
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://tools.test",))
    portal = PublishedCatalog(database, manifest)
    created = await portal.create_private_connector(
        owner.id,
        endpoint="https://tools.test/mcp",
        label="Private API",
        allowed_tools=[{"name": "read"}],
        authentication=WebAuthPolicy(method="bearer", scope="personal"),
    )
    async with database.transaction() as store:
        assert await store.read_catalog_credentials(created.id) is None
        connection = await store.save_credential(
            owner.id,
            created.id,
            method="personal",
            secrets={"access_token": "fixture-material"},
        )
        await store.delete_principal(operator.id, owner.id)
    async with database.transaction() as store:
        assert await store.get_connector(created.id) is None
        assert await store.session.get(CatalogDefinition, created.id) is None
        assert await store.session.get(ConnectionSecret, connection.id) is None
        assert await store.session.get(CatalogImportRecord, created.id) is not None


async def test_private_catalog_enforces_transport_approvals_and_active_owner(database, monkeypatch):
    owner = await _principal(database)
    origin = "http://tools.test"
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=(origin,))
    portal = PublishedCatalog(database, manifest)
    fixed_identifier = uuid4()
    monkeypatch.setattr("code_mode_gateway.catalog.published.uuid4", lambda: fixed_identifier)
    metadata = {
        "label": "Private tools",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    endpoint = f"{origin}/mcp"
    with pytest.raises(CatalogAuthenticationError, match="requires an HTTPS endpoint"):
        await portal.create_private_connector(
            owner.id,
            endpoint=endpoint,
            authentication=WebAuthPolicy(method="mtls", scope="personal"),
            **metadata,
        )
    created = await portal.create_private_connector(owner.id, endpoint=endpoint, **metadata)
    with pytest.raises(CatalogIdentifierConflictError, match="ID already reserved"):
        await portal.create_private_connector(owner.id, endpoint=endpoint, **metadata)
    revoked = PublishedCatalog(
        database, manifest.model_copy(update={"custom_endpoint_origins": ("https://other.test",)})
    )
    version = {"expected_revision": created.revision}
    assert created.id not in (await revoked.current()).sources
    with pytest.raises(CatalogConflictError, match="endpoint is no longer approved"):
        await revoked.update_private_connector(owner.id, created.id, **version, **metadata)

    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == owner.id).values(suspended_at=datetime.now(UTC))
        )
    with pytest.raises(CatalogNotFoundError, match="Account not found"):
        await portal.create_private_connector(owner.id, endpoint=endpoint, **metadata)
    with pytest.raises(CatalogNotFoundError, match="Account not found"):
        await portal.update_private_connector(owner.id, created.id, **version, **metadata)
    with pytest.raises(CatalogNotFoundError, match="Account not found"):
        await portal.delete_private_connector(owner.id, created.id, **version)


@pytest.mark.parametrize("archived", [False, True])
async def test_catalog_delete_cascades_and_prevents_reimport(
    database, mcp_database, personal_manifest, archived
):
    (profile,) = personal_manifest.upstreams
    admin = PublishedCatalog(database, personal_manifest)
    actor = await _principal(database)
    user = await _principal(database)
    state, browser = (_digest(uuid4().hex) for _ in range(2))
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    await admin.bootstrap()
    (installed,) = [item for item in await admin.admin_catalog() if item.id == profile.id]
    async with database.transaction() as store:
        connection = await store.save_credential(
            user.id, profile.id, method="personal", secrets={"access_token": "fixture-token"}
        )
        await store.add_oauth_attempt(
            state,
            browser,
            "connector-oauth",
            "fixture-verifier",
            None,
            datetime.now(UTC) + timedelta(minutes=5),
            principal_id=user.id,
            connector_id=profile.id,
        )
    revision = installed.revision
    if archived:
        await admin.archive_connector(actor.id, profile.id, expected_revision=revision)
        (installed,) = [item for item in await admin.admin_catalog() if item.id == profile.id]
        assert installed.archived
        revision = installed.revision

    with pytest.raises(AccountForbiddenError):
        await admin.delete_connector(user.id, profile.id, expected_revision=revision)
    with pytest.raises(CatalogConflictError, match="changed"):
        await admin.delete_connector(actor.id, profile.id, expected_revision=revision + 1)
    async with mcp_database.session() as session, session.begin():
        assert await session.get(Connector, profile.id) is not None
        with pytest.raises(ProgrammingError, match="permission denied"):
            async with session.begin_nested():
                await session.execute(delete(Connector).where(Connector.id == profile.id))

    await admin.delete_connector(actor.id, profile.id, expected_revision=revision)
    await PublishedCatalog(database, personal_manifest).bootstrap()
    async with database.session() as session:
        assert await session.get(CatalogImportRecord, profile.id) is not None
        assert await session.get(Connector, profile.id) is None
        assert await session.get(CatalogDefinition, profile.id) is None
        assert await session.get(Connection, connection.id) is None
        assert await session.get(ConnectionSecret, connection.id) is None
        assert await session.get(OAuthRecord, state) is None
        audit = await session.scalar(
            select(AuditEvent).where(
                AuditEvent.connector_id == profile.id,
                AuditEvent.action == "admin.catalog.delete",
            )
        )
        assert audit is not None
        assert audit.principal_id == actor.id
    runtime = PublishedCatalog(mcp_database, personal_manifest)
    assert profile.id not in (await runtime.current()).sources
    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await admin.delete_connector(actor.id, profile.id, expected_revision=revision)
    with pytest.raises(CatalogConflictError, match="ID is already reserved"):
        await admin.create_connector(
            actor.id,
            profile.id,
            connector_id=profile.id,
            namespace=profile.namespace,
            label="Reserved ID",
            allowed_tools=[{"name": "read"}],
        )


async def test_a_tool_handle_cannot_follow_its_namespace_to_a_replacement_connector(
    database, mcp_database, personal_manifest
):
    (personal,) = personal_manifest.upstreams
    profile = personal.model_copy(update={"auth": None})
    manifest = Manifest(version=1, upstreams=(profile,))
    admin = PublishedCatalog(database, manifest)
    actor = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    await admin.bootstrap()
    runtime = PublishedCatalog(mcp_database, manifest)
    upstream = FastMCP("Fixture")
    calls = []

    @upstream.tool(annotations=ToolAnnotations(read_only_hint=True))
    def read() -> str:
        calls.append("read")
        return "ok"

    provider = CatalogProvider(
        manifest,
        Metrics(),
        client_factory=lambda _source: Client(upstream),
        load_catalog=runtime.current,
    )
    name = f"{profile.namespace}___read"
    original_tool = await provider.get_tool(name)
    active_revision = (await runtime.current()).active_revision(profile.id)
    assert original_tool is not None
    assert active_revision is not None
    await admin.delete_connector(actor.id, profile.id, expected_revision=active_revision)
    replacement_id = f"new-{uuid4().hex[:12]}"
    created = await admin.create_connector(
        actor.id,
        profile.id,
        connector_id=replacement_id,
        namespace=profile.namespace,
        label="Replacement",
        allowed_tools=[{"name": "read"}],
    )
    await admin.update_connector(
        actor.id,
        replacement_id,
        expected_revision=created.revision,
        label=created.label,
        description=created.description,
        tags=created.tags,
        allowed_tools=created.allowed_tools,
        enabled=True,
    )
    with pytest.raises(ToolError, match="definition has changed"):
        await original_tool.run({})
    assert calls == []
    replacement_tool = await provider.get_tool(name)
    assert replacement_tool is not None
    await replacement_tool.run({})
    assert calls == ["read"]


async def test_connector_deletion_during_token_probe_cannot_restore_connection(
    database, personal_manifest, monkeypatch
):
    (profile,) = personal_manifest.upstreams
    portal = ConnectorService(database, personal_manifest, persistent_catalog=True)
    actor = await _principal(database)
    user = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    await portal.bootstrap()
    revision = (await portal.current()).active_revision(profile.id)
    assert revision is not None

    async def probe_then_delete(_source, _token):
        await portal.delete_connector(actor.id, profile.id, expected_revision=revision)
        return True

    monkeypatch.setattr(portal, "_probe", probe_then_delete)
    with pytest.raises(ConnectorError, match="connector changed"):
        await portal.set_token(user.id, profile.id, "fixture-token")
    async with database.transaction() as store:
        assert await store.get_connector(profile.id) is None
        assert await store.get_connection(user.id, profile.id) is None


async def test_catalog_probe_reads_a_disabled_shared_connector_without_publishing_changes(
    database, personal_manifest, monkeypatch
):
    (personal,) = personal_manifest.upstreams
    shared_id = f"shared-{personal.id}"
    profile = personal.model_copy(update={"id": shared_id, "namespace": shared_id, "auth": None})
    manifest = Manifest(version=1, upstreams=(profile, personal))
    admin = ConnectorService(database, manifest, persistent_catalog=True)
    actor = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    await admin.bootstrap()
    await admin.set_global_enabled(profile.id, enabled=False, actor_id=actor.id)
    tool_name = f"{profile.namespace}___read"
    probe = AsyncMock(return_value=[SimpleNamespace(name=tool_name)])
    monkeypatch.setattr(admin, "_list_upstream_tools", probe)

    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await admin.test_catalog_connector(actor.id, "unknown")
    assert (await admin.test_catalog_connector(actor.id, personal.id)).status == "personal"
    probe.assert_not_awaited()

    before = await admin.current()
    result = await admin.test_catalog_connector(actor.id, profile.id)
    assert result.status == "ready"
    assert result.tools == (tool_name,)
    probe.assert_awaited_once_with(before.sources[profile.id], None)
    after = await admin.current()
    assert after.stamp == before.stamp
    assert after.active_revision(profile.id) is None

    probe.side_effect = RuntimeError("Private upstream diagnostic")
    failed = await admin.test_catalog_connector(actor.id, profile.id)
    assert failed.status == "unavailable"
    assert failed.tools == ()

    async def probe_during_publication(_source, _token):
        await admin.set_global_enabled(profile.id, enabled=True, actor_id=actor.id)
        return [SimpleNamespace(name=tool_name)]

    probe.side_effect = probe_during_publication
    with pytest.raises(CatalogConflictError, match="changed"):
        await admin.test_catalog_connector(actor.id, profile.id)


async def test_active_connection_cannot_outlive_a_global_disable(
    database, mcp_database, personal_manifest
):
    (profile,) = personal_manifest.upstreams
    portal = ConnectorService(database, personal_manifest, persistent_catalog=True)
    gateway = ConnectorService(mcp_database, personal_manifest, persistent_catalog=True)
    actor = await _principal(database)
    user = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    await portal.bootstrap()
    async with database.transaction() as store:
        await store.save_credential(
            user.id,
            profile.id,
            method="personal",
            secrets={"access_token": "fixture-personal"},
        )
        await store.set_connection_enabled(user.id, profile.id, enabled=True)
    credential = await gateway.credential(user.id, profile.id)
    assert await gateway.is_current(user.id, profile.id, credential)

    with pytest.raises(ConnectorError, match="administrator is required"):
        await portal.set_global_enabled(profile.id, enabled=False)
    with pytest.raises(ConnectorError, match="Connector not found"):
        await portal.set_global_enabled("unknown", enabled=False, actor_id=actor.id)

    assert profile.id in await gateway.available(user.id)
    await portal.set_global_enabled(profile.id, enabled=False, actor_id=actor.id)
    assert profile.id not in await gateway.available(user.id)
    assert not await gateway.is_current(user.id, profile.id, credential)


async def test_catalog_rejects_rebinding_published_profile_to_changed_transport(
    database, mcp_database, personal_manifest
):
    profile = personal_manifest.upstreams[0]
    admin = PublishedCatalog(database, personal_manifest)
    await admin.bootstrap()
    assert (await admin.current()).active_revision(profile.id) == 1
    actor = await _principal(database)
    async with database.transaction() as store:
        await store.save_credential(
            actor.id,
            profile.id,
            method="personal",
            secrets={"access_token": "fixture-personal"},
        )
        await store.set_connection_enabled(actor.id, profile.id, enabled=True)
    changed = Manifest(
        version=1,
        upstreams=(profile.model_copy(update={"url": "https://other.invalid/mcp"}),),
    )
    drifted = PublishedCatalog(mcp_database, changed)
    assert profile.id not in (await drifted.current()).sources
    gateway = ConnectorService(mcp_database, changed, persistent_catalog=True)
    assert await gateway.available(actor.id) == {}
    with pytest.raises(ConnectorError, match="not found"):
        await gateway.credential(actor.id, profile.id)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == actor.id).values(is_admin=True)
        )
    with pytest.raises(CatalogConflictError, match="approved connection profile has changed"):
        await PublishedCatalog(database, changed).update_connector(
            actor.id,
            profile.id,
            expected_revision=1,
            label="Transport changed",
            description="",
            tags=(),
            allowed_tools=[{"name": "read"}],
            enabled=True,
        )
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with database.session() as session, session.begin():
            await session.execute(
                update(CatalogDefinition)
                .where(CatalogDefinition.connector_id == profile.id)
                .values(profile_identity="f" * 64)
            )
    with pytest.raises(ProgrammingError, match="permission denied"):
        async with mcp_database.session() as session, session.begin():
            await session.execute(
                update(CatalogDefinition)
                .where(CatalogDefinition.connector_id == profile.id)
                .values(label="Unapproved edit")
            )


async def test_in_flight_personal_token_replacement_does_not_restore_deleted_connection(
    database, personal_manifest, monkeypatch
):
    alice = await _principal(database)
    connector_id = personal_manifest.upstreams[0].id
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)
        await store.save_credential(
            alice.id, connector_id, method="personal", secrets={"access_token": "fixture-token"}
        )
    portal = ConnectorService(database, personal_manifest)
    started = asyncio.Event()
    release = asyncio.Event()

    async def probe(_source, _token):
        started.set()
        await release.wait()
        return True

    monkeypatch.setattr(portal, "_probe", probe)
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:

        async def replace_token():
            with pytest.raises(ConnectorError, match="connection changed"):
                await portal.set_token(alice.id, connector_id, "fixture-replacement")

        tasks.create_task(replace_token())
        await started.wait()
        await portal.delete(alice.id, connector_id)
        release.set()
    assert (await portal.list_connectors(alice.id))[0].status == "disconnected"


async def test_catalogue_revision_requires_an_active_secret_row(
    database, mcp_database, personal_manifest
):
    user = await _principal(database)
    connector_id = personal_manifest.upstreams[0].id
    gateway = ConnectorService(mcp_database, personal_manifest)
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)
    assert await gateway.available(user.id) == {}
    with pytest.raises(ConnectorError, match="new token"):
        await gateway.credential(user.id, connector_id)

    async with database.transaction() as store:
        connection = await store.save_credential(
            user.id,
            connector_id,
            method="personal",
            secrets={"access_token": "fixture-personal"},
        )
    assert await gateway.available(user.id) == {}
    with pytest.raises(ConnectorError, match="inactive"):
        await gateway.credential(user.id, connector_id)

    async with database.transaction() as store:
        await store.set_connection_enabled(user.id, connector_id, enabled=True)
    active = await gateway.credential(user.id, connector_id)
    assert await gateway.is_current(user.id, connector_id, active)
    assert (await gateway.available(user.id))[connector_id][2] == connection.id
    async with database.session() as session, session.begin():
        await session.execute(
            delete(ConnectionSecret).where(ConnectionSecret.connection_id == connection.id)
        )
    assert await gateway.available(user.id) == {}
    assert not await gateway.is_current(user.id, connector_id, active)
    assert (await gateway.list_connectors(user.id))[0].status == "connected"
    with pytest.raises(ConnectorError, match="new token"):
        await gateway.credential(user.id, connector_id)


async def test_recreated_connection_gets_new_cache_stamp_even_at_same_revision(
    database, mcp_database, personal_manifest
):
    user = await _principal(database)
    connector_id = personal_manifest.upstreams[0].id
    portal = ConnectorService(database, personal_manifest)
    gateway = ConnectorService(mcp_database, personal_manifest)
    async with database.transaction() as store:
        await store.ensure_connector(connector_id)
        await store.save_credential(
            user.id, connector_id, method="personal", secrets={"access_token": "fixture-one"}
        )
        await store.set_connection_enabled(user.id, connector_id, enabled=True)
    original = await gateway.credential(user.id, connector_id)
    original_stamp = (await gateway.available(user.id))[connector_id]

    await portal.delete(user.id, connector_id)
    assert await gateway.available(user.id) == {}
    assert not await gateway.is_current(user.id, connector_id, original)
    async with database.transaction() as store:
        await store.save_credential(
            user.id, connector_id, method="personal", secrets={"access_token": "fixture-two"}
        )
        await store.set_connection_enabled(user.id, connector_id, enabled=True)
    recreated_stamp = (await gateway.available(user.id))[connector_id]
    assert recreated_stamp[:2] == original_stamp[:2]
    assert recreated_stamp[2] != original_stamp[2]
    assert not await gateway.is_current(user.id, connector_id, original)
    recreated = await gateway.credential(user.id, connector_id)
    assert await gateway.is_current(user.id, connector_id, recreated)

    await portal.set_global_enabled(connector_id, enabled=False)
    assert await gateway.available(user.id) == {}
    assert not await gateway.is_current(user.id, connector_id, recreated)


async def test_active_user_counts_use_only_the_allowlisted_connection_metadata(database):
    suffix = uuid4().hex[:12]
    primary = f"primary-{suffix}"
    disabled = f"disabled-{suffix}"
    external = f"external-{suffix}"
    empty = f"empty-{suffix}"
    configured_secret = {"access_token": "fixture-personal"}

    async with database.transaction() as store:
        for connector_id in (primary, disabled, external, empty):
            await store.ensure_connector(connector_id)
        principal_ids = {
            entry: (
                await store.upsert_principal("https://test-issuer.invalid", f"{entry}-{suffix}")
            ).id
            for entry in ("active", "paused", "suspended", "reconnect", "shared", "orphan")
        }
        connections = {
            entry: await store.save_credential(
                principal_id,
                primary,
                method="personal",
                secrets=configured_secret,
            )
            for entry, principal_id in principal_ids.items()
            if entry != "shared"
        }
        active = principal_ids["active"]
        await store.save_credential(
            active,
            primary,
            method="personal",
            secrets={"access_token": "replacement-fixture"},
        )
        for entry in ("active", "suspended", "reconnect", "orphan"):
            await store.set_connection_enabled(principal_ids[entry], primary, enabled=True)
        await store.set_shared_connection_enabled(principal_ids["shared"], primary, enabled=True)
        for connector_id in (disabled, external):
            await store.save_credential(
                active, connector_id, method="personal", secrets=configured_secret
            )
            await store.set_connection_enabled(active, connector_id, enabled=True)
        await store.upsert_connector(disabled, enabled=False)
        await store.set_principal_suspended(principal_ids["suspended"], suspended=True)
        await store.set_connection_status(principal_ids["reconnect"], primary, "reconnect")
        await store.session.execute(
            delete(ConnectionSecret).where(
                ConnectionSecret.connection_id == connections["orphan"].id
            )
        )

    async with database.session() as session:
        reader = Store(session)
        allowed = {primary, disabled, empty}
        assert await reader.active_connection_counts(allowed, method="personal") == {primary: 1}
        assert await reader.active_connection_counts(allowed, method="shared") == {primary: 1}
        assert await reader.active_connection_counts({external}, method="personal") == {external: 1}
        assert await reader.active_connection_counts(set(), method="personal") == {}


async def test_personal_connection_can_be_reconfigured_as_shared(
    database, mcp_database, monkeypatch
):
    user = await _principal(database)
    connector_id = f"shared-{uuid4().hex[:12]}"
    tool_name = f"{connector_id}___read"
    manifest = Manifest.model_validate(
        {
            "version": 1,
            "upstreams": [
                {
                    "id": connector_id,
                    "namespace": connector_id,
                    "url": "https://shared.invalid/mcp",
                    "allowed_tools": [{"name": "read"}],
                }
            ],
        }
    )
    portal = ConnectorService(database, manifest, persistent_catalog=True)
    gateway = ConnectorService(mcp_database, manifest, persistent_catalog=True)
    await portal.bootstrap()
    async with database.transaction() as store:
        row = await store.save_credential(
            user.id,
            connector_id,
            method="personal",
            secrets={"access_token": "personal-fixture-token"},
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        assert await store.set_connection_enabled(user.id, connector_id, enabled=True)
        original_secret = await store.session.get(ConnectionSecret, row.id)
        assert original_secret is not None

    [inactive] = await portal.list_connectors(user.id)
    assert (inactive.enabled, inactive.active_count) == (False, 0)
    assert connector_id not in await gateway.available(user.id)

    await portal.set_enabled(user.id, connector_id, enabled=False)
    async with database.transaction() as store:
        personal_credential = await store.read_credential(user.id, connector_id)
        assert personal_credential is not None
        assert personal_credential.connection.method == "personal"

    await portal.set_enabled(user.id, connector_id, enabled=True)
    [active] = await portal.list_connectors(user.id)
    assert (active.enabled, active.active_count) == (True, 1)
    assert connector_id in await gateway.available(user.id)
    async with database.transaction() as store:
        shared = await store.get_connection(user.id, connector_id)
        assert shared is not None
        assert (shared.id, shared.method, shared.expires_at) == (row.id, "shared", None)
        assert await store.read_credential(user.id, connector_id) is None
        published_secret = await store.session.get(ConnectionSecret, row.id)
        assert published_secret is not None
        assert published_secret.ciphertext == original_secret.ciphertext

    remote = FastMCP("Shared fixture")

    @remote.tool(annotations=ToolAnnotations(read_only_hint=True))
    def read() -> str:
        return "ok"

    def connect(source, *, token):
        assert source.id == connector_id
        assert token is None
        return Client(remote)

    monkeypatch.setattr("code_mode_gateway.upstreams.personal.connect", connect)
    catalog = await portal.list_tools(user.id, connector_id)
    assert catalog.status == "ready"
    assert [(tool.name, tool.status) for tool in catalog.tools] == [(tool_name, "available")]


async def _assert_connector_not_exposed(client, search_client, tool_name):
    assert tool_name not in repr(await client.call_tool("search", {"query": "inventory"}))
    assert tool_name not in repr(
        await search_client.call_tool("search_tools", {"query": "inventory"})
    )
    schema = await client.call_tool("get_schema", {"tools": [tool_name]})
    assert "Tools not found" in repr(schema)
    with pytest.raises(ToolError):
        await client.call_tool(tool_name, {})
    with pytest.raises(ToolError):
        await search_client.call_tool("call_tool", {"name": tool_name, "arguments": {}})
    with pytest.raises(ToolError):
        await client.call_tool("execute", {"code": f"return await call_tool({tool_name!r}, {{}})"})


@pytest.mark.parametrize("disable_scope", ["catalog", "account"])
async def test_connector_deactivation_blocks_the_next_monty_call(
    database, mcp_database, disable_scope
):
    admin = await _principal(database)
    user = await _principal(database)
    async with database.session() as session, session.begin():
        await session.execute(
            update(Principal).where(Principal.id == admin.id).values(is_admin=True)
        )
    connector_id = f"live-{uuid4().hex[:12]}"
    tool_name = f"{connector_id}___read_inventory"
    manifest = Manifest(
        version=1,
        upstreams=(
            Upstream.model_validate(
                {
                    "id": connector_id,
                    "namespace": connector_id,
                    "url": "https://fixture.invalid/mcp",
                    "allowed_tools": [{"name": "read_inventory"}],
                }
            ),
        ),
    )
    admin_catalog = ConnectorService(database, manifest, persistent_catalog=True)
    await admin_catalog.bootstrap()
    initial = next(row for row in await admin_catalog.admin_catalog() if row.id == connector_id)

    dispatched = []
    upstream = FastMCP("read-only fixture")

    @upstream.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def read_inventory() -> dict[str, int]:
        dispatched.append(1)
        if len(dispatched) == 1 and disable_scope == "account":
            await admin_catalog.set_enabled(user.id, connector_id, enabled=False)
        elif len(dispatched) == 1:
            await admin_catalog.update_connector(
                admin.id,
                connector_id,
                expected_revision=initial.revision,
                label=initial.label,
                description=initial.description,
                tags=initial.tags,
                allowed_tools=initial.allowed_tools,
                enabled=False,
            )
        return {"calls": len(dispatched)}

    gateway_catalog = ConnectorService(mcp_database, manifest, persistent_catalog=True)
    authority = SimpleNamespace(
        principal=lambda: BearerPrincipal(user.id, uuid4()),
        is_current=AsyncMock(return_value=True),
    )

    def replica(profile):
        metrics = Metrics()
        provider = CatalogProvider(
            manifest,
            metrics,
            client_factory=lambda _source: Client(upstream),
            managed=ManagedCatalogAccess(authority, gateway_catalog),
            load_catalog=gateway_catalog.current,
        )
        return Client(build_server(profile, provider, metrics))

    async with replica("code") as client, replica("search-only") as other:
        # A previously selected tool cannot activate its connector for this account.
        [view] = await admin_catalog.list_connectors(user.id)
        assert (view.globally_enabled, view.enabled) == (True, False)
        assert view.active_count == 0
        assert (await admin_catalog.list_tools(user.id, connector_id)).status == "inactive"
        await _assert_connector_not_exposed(client, other, tool_name)
        assert dispatched == []

        await admin_catalog.set_enabled(user.id, connector_id, enabled=False)
        await admin_catalog.set_enabled(user.id, connector_id, enabled=True)
        async with database.transaction() as store:
            assert await store.read_credential(user.id, connector_id) is None
        [view] = await admin_catalog.list_connectors(user.id)
        assert view.enabled
        assert view.active_count == 1
        assert tool_name in repr(await client.call_tool("search", {"query": "inventory"}))
        assert tool_name in repr(await other.call_tool("search_tools", {"query": "inventory"}))
        code = f"await call_tool({tool_name!r}, {{}})\nreturn await call_tool({tool_name!r}, {{}})"
        with pytest.raises(ToolError):
            await client.call_tool("execute", {"code": code})
        await _assert_connector_not_exposed(client, other, tool_name)
        assert dispatched == [1]
        [view] = await admin_catalog.list_connectors(user.id)
        assert view.active_count == 0
        assert view.enabled == (disable_scope == "catalog")
        assert view.globally_enabled == (disable_scope == "account")


async def test_private_connector_sql_ignores_forged_account_activation(database, mcp_database):
    alice = await _principal(database)
    bob = await _principal(database)
    origin = "https://forged-catalog.invalid"
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=(origin,))
    portal = ConnectorService(database, manifest, persistent_catalog=True)
    gateway = ConnectorService(mcp_database, manifest, persistent_catalog=True)
    draft = await portal.create_private_connector(
        alice.id,
        endpoint=f"{origin}/mcp",
        label="Private inventory",
        allowed_tools=[{"name": "read"}],
    )
    async with database.transaction() as store:
        for user in (alice, bob):
            await store.set_shared_connection_enabled(user.id, draft.id, enabled=True)

    async with mcp_database.transaction() as store:
        assert draft.id in await store.active_connection_revisions(
            alice.id, (draft.id,), method="shared"
        )
        assert await store.active_connection_revisions(bob.id, (draft.id,), method="shared") == {}
        assert await store.active_connection_counts((draft.id,), method="shared") == {draft.id: 1}

    credential = await gateway.credential(alice.id, draft.id)
    assert credential.token is None
    assert await gateway.is_current(alice.id, draft.id, credential)
    assert not await gateway.is_current(bob.id, draft.id, credential)
    assert await gateway.available(bob.id) == {}
    with pytest.raises(ConnectorError, match="Connector not found"):
        await gateway.credential(bob.id, draft.id)
    with pytest.raises(CatalogNotFoundError, match="Connector not found"):
        await portal.test_private_connector(bob.id, draft.id)
