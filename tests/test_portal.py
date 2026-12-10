from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2
import pytest
from joserfc import jwt
from joserfc.jwk import RSAKey
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from code_mode_gateway.catalog.config import Manifest, Upstream
from code_mode_gateway.catalog.published import (
    CatalogConflictError,
    CatalogIdentifierConflictError,
    CatalogNotFoundError,
    CatalogValidationError,
    PublishedCatalog,
)
from code_mode_gateway.catalog.selection import DiscoveredTool
from code_mode_gateway.persistence import Database
from code_mode_gateway.persistence.accounts import (
    AccountConflictError,
    AccountForbiddenError,
    AccountNotFoundError,
)
from code_mode_gateway.persistence.connections import SHARED_CONNECTION_METHOD
from code_mode_gateway.portal import __main__ as portal_cli
from code_mode_gateway.portal import bootstrap_admin
from code_mode_gateway.portal.app import build_app
from code_mode_gateway.portal.http import Portal
from code_mode_gateway.portal.oidc import OIDCClient
from code_mode_gateway.portal.security import digest
from code_mode_gateway.portal.settings import PortalSettings
from code_mode_gateway.upstreams.personal import (
    ConnectorCatalog,
    ConnectorError,
    ConnectorView,
)
from code_mode_gateway.usage.report import UsageDays, UsageReport, UsageTotals

PUBLIC = "https://portal.example.test"
ISSUER = "https://idp.example.test/realms/codemode"


class PortalStore:
    def __init__(self):
        self.user = SimpleNamespace(
            id=uuid4(),
            subject="test-user",
            account_type="oidc",
            display_name="Test <Alice>",
            is_admin=False,
            email=None,
            suspended_at=None,
            created_at=datetime.now(UTC),
        )
        self.sessions = {}
        self.attempts = {}
        self.tokens = {}
        self.events = []
        self.ready = True
        self.other = SimpleNamespace(
            id=uuid4(),
            subject="other",
            account_type="oidc",
            display_name="Autre compte",
            is_admin=False,
            email=None,
            suspended_at=None,
            created_at=datetime.now(UTC),
        )
        self.deleted_accounts = set()
        self.connector_instances = {"github": self._connector_instance("github")}
        self.shared_connections = {}

    @staticmethod
    def _connector_instance(connector_id):
        return SimpleNamespace(id=connector_id, enabled=True, updated_at=datetime.now(UTC))

    @asynccontextmanager
    async def transaction(self):
        yield self

    async def check(self):
        if not self.ready:
            raise RuntimeError("unavailable")

    async def upsert_principal(self, issuer, subject, **metadata):
        assert issuer == ISSUER
        assert subject == self.user.subject
        for key, value in metadata.items():
            setattr(self.user, key, value)
        return self.user

    async def get_principal(self, principal_id):
        if principal_id in self.deleted_accounts:
            return None
        return {self.user.id: self.user, self.other.id: self.other}.get(principal_id)

    async def get_session(self, handle):
        return self.sessions.get(handle)

    async def create_session(self, principal_id, handle_digest, csrf_digest, expires_at):
        self.sessions[handle_digest] = SimpleNamespace(
            principal_id=principal_id,
            handle_digest=handle_digest,
            csrf_digest=csrf_digest,
            expires_at=expires_at,
        )

    async def revoke_session(self, handle_digest):
        return self.sessions.pop(handle_digest, None) is not None

    async def add_oauth_attempt(self, state, binding, purpose, verifier, nonce_digest, _expires):
        self.attempts[state, binding, purpose] = SimpleNamespace(
            verifier=verifier,
            nonce_digest=nonce_digest,
        )

    async def consume_oauth_attempt(self, state, binding, purpose):
        return self.attempts.pop((state, binding, purpose), None)

    async def issue_mcp_token(self, _principal_id, label, expires_at):
        token = SimpleNamespace(
            id=uuid4(),
            label=label,
            created_at=datetime.now(UTC),
            expires_at=expires_at,
            revoked_at=None,
        )
        self.tokens[token.id] = token
        return token, "synthetic-portal-issued-token"

    async def list_mcp_tokens(self, _principal_id):
        return list(self.tokens.values())

    async def revoke_mcp_token(self, _principal_id, token_id):
        token = self.tokens.get(token_id)
        if token is None or token.revoked_at is not None:
            return False
        token.revoked_at = datetime.now(UTC)
        return True

    async def audit(self, principal_id, action, **_fields):
        self.events.append((principal_id, action))

    async def list_principals(self):
        return [user for user in (self.user, self.other) if user.id not in self.deleted_accounts]

    async def list_principals_page(self, query, page, _size):
        matching = [
            item
            for item in await self.list_principals()
            if query.casefold() in item.display_name.casefold()
        ]
        return matching, len(matching), min(page, 1)

    async def lock_administrator(self, principal_id):
        principal = await self.get_principal(principal_id)
        if principal is None or principal.suspended_at is not None or not principal.is_admin:
            raise AccountForbiddenError

    async def change_principal_role(self, actor_id, principal_id, role):
        await self.lock_administrator(actor_id)
        if actor_id == principal_id and role == "user":
            raise AccountConflictError("You cannot change your own administrator role.")
        principal = await self.get_principal(principal_id)
        if principal is None:
            raise AccountNotFoundError
        is_admin = role == "admin"
        changed = principal.is_admin != is_admin
        principal.is_admin = is_admin
        return changed

    async def delete_principal(self, actor_id, principal_id):
        await self.lock_administrator(actor_id)
        if actor_id == principal_id:
            raise AccountConflictError("You cannot delete your own account.")
        if await self.get_principal(principal_id) is None:
            raise AccountNotFoundError("Account not found.")
        self.deleted_accounts.add(principal_id)

    async def list_connectors(self):
        return list(self.connector_instances.values())

    async def ensure_connector(self, connector_id):
        self.connector_instances.setdefault(connector_id, self._connector_instance(connector_id))

    async def get_connector(self, connector_id):
        return self.connector_instances.get(connector_id)

    async def list_connections(self, principal_id):
        return [
            connection
            for (owner, _), connection in self.shared_connections.items()
            if owner == principal_id
        ]

    async def get_connection(self, principal_id, connector_id):
        return self.shared_connections.get((principal_id, connector_id))

    async def set_shared_connection_enabled(self, principal_id, connector_id, *, enabled):
        connection = self.shared_connections.setdefault(
            (principal_id, connector_id),
            SimpleNamespace(
                id=uuid4(),
                connector_id=connector_id,
                method=SHARED_CONNECTION_METHOD,
                status="connected",
                revision=0,
            ),
        )
        connection.enabled = enabled
        connection.revision += 1

    async def active_connection_counts(self, connector_ids, *, method):
        return {
            connector_id: sum(
                item.connector_id == connector_id and item.enabled and item.method == method
                for item in self.shared_connections.values()
            )
            for connector_id in connector_ids
        }


class PortalConnectors:
    def __init__(self):
        self.saved = {}
        self.enabled = {}
        self.github_available = True
        self.reconnect = set()
        self.catalogs = {}
        self.catalog_requests = []

    async def list_connectors(self, principal_id):
        views = []
        for label, globally_enabled in (("GitHub", self.github_available), ("Jira", True)):
            connector_id = label.lower()
            connection = (principal_id, connector_id)
            connected = connection in self.saved
            status = "ready" if connected else "disconnected"
            if connection in self.reconnect:
                status = "reconnect"
            views.append(
                ConnectorView(
                    id=connector_id,
                    label=label,
                    globally_enabled=globally_enabled,
                    enabled=self.enabled.get(connection, connected),
                    status=status,
                    description="Référentiel <interne>." if connector_id == "github" else "",
                )
            )
        return views

    async def list_tools(self, principal_id, connector_id):
        self.catalog_requests.append((principal_id, connector_id))
        try:
            return self.catalogs[principal_id, connector_id]
        except KeyError:
            raise ConnectorError("private connector diagnostic") from None

    async def set_token(self, principal_id, connector_id, token):
        if connector_id == "github" and not self.github_available:
            raise ConnectorError("disabled")
        connection = (principal_id, connector_id)
        self.saved[connection] = token
        self.reconnect.discard(connection)

    async def set_enabled(self, principal_id, connector_id, enabled):
        self.enabled[principal_id, connector_id] = enabled

    async def set_global_enabled(self, connector_id, enabled, *, actor_id=None):  # noqa: ARG002
        if connector_id != "github":
            raise ConnectorError("unknown connector")
        self.github_available = enabled

    async def test(self, principal_id, connector_id):
        return (principal_id, connector_id) in self.saved

    async def delete(self, principal_id, connector_id):
        self.saved.pop((principal_id, connector_id), None)


@pytest.fixture
async def portal_fixture():
    settings = PortalSettings(
        portal_public_url=PUBLIC,
        portal_mcp_url="https://mcp.example.test/mcp",
        oidc_issuer=ISSUER,
        oidc_client_id="portal-client",
        oidc_client_secret_file=Path("/run/secrets/oidc"),
        oidc_discovery_url="https://keycloak.internal/oidc",
        oidc_token_url="https://keycloak.internal/token",  # noqa: S106 - endpoint, not a credential
        oidc_jwks_url="https://keycloak.internal/jwks",
        codemode_database_url_file=Path("/run/secrets/db"),
        codemode_fernet_keyring_file=Path("/run/secrets/fernet"),
    )
    store = PortalStore()
    connectors = PortalConnectors()
    key = RSAKey.generate_key(parameters={"kid": "login-key"})
    claims = {"nonce": "", "admin": False, "issuer": ISSUER}

    def idp(request):
        if request.url.path == "/oidc":
            return httpx2.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
                },
            )
        if request.url.path == "/token":
            query = parse_qs(request.content.decode())
            assert query["code"] == ["synthetic-auth-code"]
            assert query["redirect_uri"] == [f"{PUBLIC}/auth/callback"]
            assert digest(query["code_verifier"][0]) == claims["pkce_digest"]
            assert request.headers["authorization"].startswith("Basic ")
            issued = datetime.now(UTC)
            id_token = jwt.encode(
                {"alg": "RS256", "kid": "login-key"},
                {
                    "iss": claims["issuer"],
                    "sub": store.user.subject,
                    "aud": claims.get("audience", settings.oidc_client_id),
                    "iat": int(
                        (issued + timedelta(seconds=claims.get("issued_offset", 0))).timestamp()
                    ),
                    "exp": int(
                        (issued + timedelta(seconds=claims.get("expires_offset", 300))).timestamp()
                    ),
                    "nonce": claims.get("nonce_override", claims["nonce"]),
                    "nbf": claims.get("nbf"),
                    "name": store.user.display_name,
                    "email": "alice@example.test",
                    "email_verified": True,
                    "roles": ["codemode-admin"] if claims["admin"] else [],
                },
                key,
            )
            return httpx2.Response(200, json={"id_token": id_token})
        assert request.url.path == "/jwks"
        return httpx2.Response(200, json={"keys": [key.as_dict()]})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(idp)) as http:
        oidc = OIDCClient(settings, http, "synthetic-oidc-secret")
        app = build_app(Portal(settings, store, oidc, connectors))
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=PUBLIC
        ) as client:
            yield client, store, connectors, claims


async def login(client, store, claims):
    start = await client.get("/auth/login")
    assert start.status_code == 303
    assert "__Host-codemode_login=" in start.headers["set-cookie"]
    assert "Secure" in start.headers["set-cookie"]
    challenge = parse_qs(urlsplit(start.headers["location"]).query)
    assert challenge["code_challenge_method"] == ["S256"]
    assert challenge["redirect_uri"] == [f"{PUBLIC}/auth/callback"]
    claims["nonce"] = challenge["nonce"][0]
    attempt = next(iter(store.attempts.values()))
    claims["pkce_digest"] = digest(attempt.verifier)
    callback = f"/auth/callback?state={challenge['state'][0]}&code=synthetic-auth-code"
    return await client.get(callback), callback


async def test_oidc_login_token_visibility_csrf_and_logout(portal_fixture):
    client, store, _, claims = portal_fixture
    api = "/api/v1"
    assert (await client.get(f"{api}/session")).json()["user"] is None
    response, callback = await login(client, store, claims)
    assert response.status_code == 303
    assert response.headers["referrer-policy"] == "no-referrer"
    assert (await client.get(callback)).status_code == 400
    csrf = client.cookies["__Host-codemode_csrf"]
    session = (await client.get(f"{api}/session")).json()
    assert session["user"]["display_name"] == "Test <Alice>"
    headers = {"Origin": PUBLIC, "X-CSRF-Token": csrf}
    assert (
        await client.post(
            f"{api}/mcp-tokens", json={"label": "OpenCode"}, headers={"Origin": ISSUER}
        )
    ).status_code == 403
    created = await client.post(f"{api}/mcp-tokens", json={"label": "OpenCode"}, headers=headers)
    assert created.status_code == 201
    assert created.json()["token"] == "synthetic-portal-issued-token"  # noqa: S105
    assert created.headers["cache-control"] == "no-store"
    listed = (await client.get(f"{api}/mcp-tokens")).json()
    assert listed["items"][0]["label"] == "OpenCode"
    assert "synthetic-portal-issued-token" not in str(listed)
    token_id = next(iter(store.tokens))
    assert (
        store.tokens[token_id].expires_at.date() == (datetime.now(UTC) + timedelta(days=365)).date()
    )
    assert (await client.delete(f"{api}/mcp-tokens/{token_id}", headers=headers)).status_code == 204
    assert (await client.delete(f"{api}/session", headers=headers)).status_code == 204
    assert (await client.get(f"{api}/session")).json()["user"] is None


async def test_oidc_wrong_issuer_refused(portal_fixture):
    client, store, _, claims = portal_fixture
    claims["issuer"] = "https://wrong.example.test"
    response, _ = await login(client, store, claims)
    assert response.status_code == 400
    assert not store.sessions


@pytest.mark.parametrize(
    "claim_overrides",
    [
        {"audience": "another-client"},
        {"audience": ["portal-client", "another-client"]},
        {"issued_offset": 1_000},
        {"expires_offset": -1_000},
        {"nonce_override": "wrong-nonce"},
        {"nbf": 10**10},
    ],
)
async def test_oidc_invalid_claims_refused(portal_fixture, claim_overrides):
    client, store, _, claims = portal_fixture
    claims.update(claim_overrides)
    response, _ = await login(client, store, claims)
    assert response.status_code == 400
    assert not store.sessions


async def test_api_session_and_administration_use_local_roles(portal_fixture):
    client, store, _, claims = portal_fixture
    api = "/api/v1"
    initial = await client.get(f"{api}/session")
    assert initial.json() == {
        "user": None,
        "csrf_token": None,
        "login_url": "/auth/login",
        "service_account_login_enabled": False,
    }
    assert initial.headers["cache-control"] == "no-store"
    assert initial.headers["vary"] == "Cookie"
    local = await client.post(
        f"{api}/session",
        headers={"Origin": PUBLIC},
        json={"login": "fixture-local", "password": "fixture-password"},
    )
    assert local.status_code == 404
    claims["admin"] = True
    await login(client, store, claims)
    session = (await client.get(f"{api}/session")).json()
    assert session["user"]["role"] == "user"
    assert (await client.get(f"{api}/admin/users")).status_code == 403
    assert (await client.delete(f"{api}/admin/users/{store.other.id}")).status_code == 403
    store.user.is_admin = True
    claims["admin"] = False
    await login(client, store, claims)
    session = (await client.get(f"{api}/session")).json()
    assert session["user"]["role"] == "admin"
    assert session["user"]["id"] == str(store.user.id)
    headers = {"origin": PUBLIC, "X-CSRF-Token": session["csrf_token"]}
    users = await client.get(f"{api}/admin/users", params={"q": "alice", "page": 2})
    assert users.status_code == 200
    assert [item["id"] for item in users.json()["items"]] == [str(store.user.id)]
    assert users.json()["page"] == 1
    path = f"{api}/admin/users/{store.other.id}"
    assert (
        await client.patch(f"{path}/role", json={"role": "admin"}, headers=headers)
    ).status_code == 204
    assert store.other.is_admin
    conflict = await client.patch(
        f"{api}/admin/users/{store.user.id}/role", json={"role": "user"}, headers=headers
    )
    assert conflict.status_code == 409
    assert (
        await client.patch(
            f"{api}/admin/users/{uuid4()}/role", json={"role": "user"}, headers=headers
        )
    ).status_code == 404
    assert (await client.delete(f"{api}/session", headers=headers)).status_code == 204
    assert (await client.get(f"{api}/session")).json()["user"] is None


async def test_usage_dashboard_uses_authenticated_scope_and_validated_period(
    portal_fixture, monkeypatch
):
    client, store, _, claims = portal_fixture
    path = "/api/v1/usage"
    load = AsyncMock(
        return_value=UsageReport(
            scope="self",
            days=UsageDays.THIRTY,
            through_day=datetime.now(UTC).date(),
            updated_at=None,
            series=[],
            totals=UsageTotals(
                calls=0,
                successes=0,
                errors=0,
                timeouts=0,
                cancellations=0,
                pending_admissions=0,
                duration_sum_ms=0,
                duration_count=0,
                average_duration_ms=None,
                success_rate=None,
            ),
        )
    )
    monkeypatch.setattr("code_mode_gateway.portal.api.usage.read_usage", load)
    assert (await client.get(path)).status_code == 401
    await login(client, store, claims)
    assert (await client.get(path, params={"scope": "global"})).status_code == 403
    assert (await client.get(path, params={"days": 31})).status_code == 422
    load.assert_not_awaited()

    response = await client.get(path, params={"principal_id": str(store.other.id)})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    load.assert_awaited_once_with(store, store.user.id, UsageDays.THIRTY)
    assert response.json()["totals"]["calls"] == 0

    store.user.is_admin = True
    assert (await client.get(path, params={"scope": "global", "days": 90})).status_code == 200
    load.assert_awaited_with(store, None, UsageDays.NINETY)


async def test_api_admin_reads_usage_for_a_selected_user(portal_fixture, monkeypatch):
    client, store, _, claims = portal_fixture
    report = UsageReport(
        scope="self",
        days=UsageDays.NINETY,
        through_day=datetime.now(UTC).date(),
        updated_at=None,
        series=[],
        totals=UsageTotals(
            calls=12,
            successes=9,
            errors=2,
            timeouts=1,
            cancellations=0,
            pending_admissions=0,
            duration_sum_ms=600,
            duration_count=12,
            average_duration_ms=50,
            success_rate=0.75,
        ),
    )
    load = AsyncMock(return_value=report)
    monkeypatch.setattr("code_mode_gateway.portal.api.administration.read_usage", load)
    path = f"/api/v1/admin/users/{store.other.id}/usage"

    await login(client, store, claims)
    assert (await client.get(path)).status_code == 403
    load.assert_not_awaited()

    store.user.is_admin = True
    assert (await client.get(path, params={"days": 31})).status_code == 422
    assert (await client.get(f"/api/v1/admin/users/{uuid4()}/usage")).status_code == 404
    load.assert_not_awaited()

    response = await client.get(path, params={"days": 90})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["totals"]["calls"] == 12
    load.assert_awaited_once_with(store, store.other.id, UsageDays.NINETY)


async def test_api_personal_connections_tools_and_tokens(portal_fixture):
    client, store, connectors, claims = portal_fixture
    await login(client, store, claims)
    api = "/api/v1"
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    path = f"{api}/connections/github"
    listings = (await client.get(f"{api}/connections", params={"type": "personal"})).json()
    assert listings["filters"]["type"] == "personal"
    assert listings["total"] == 2
    assert {item["id"] for item in listings["items"]} == {"github", "jira"}
    assert listings["options"]["types"]
    credential = "synthetic-personal-api-token"
    assert (
        await client.put(f"{path}/token", json={"token": credential}, headers=headers)
    ).status_code == 204
    assert connectors.saved[(store.user.id, "github")] == credential
    assert (
        await client.put(f"{path}/state", json={"enabled": True}, headers=headers)
    ).status_code == 204
    assert (await client.post(f"{path}/test", headers=headers)).json() == {"ok": True}
    connector = (await connectors.list_connectors(store.user.id))[0]
    tool = DiscoveredTool("0", "github___read", "Fixture tool", {"type": "object"})
    excluded = DiscoveredTool(
        "1", "github___write", "Fixture write", None, exclusion_reasons=("not_read_only",)
    )
    connectors.catalogs[store.user.id, "github"] = ConnectorCatalog(
        connector, "ready", (tool, excluded)
    )
    listing = (await client.get(f"{path}/tools", params={"q": "fixture"})).json()
    assert (listing["total"], listing["available_total"], listing["excluded_total"]) == (2, 1, 1)
    assert listing["items"][0]["input_schema"]["truncated"] is False
    assert listing["items"][0]["status"] == "available"
    assert "enabled" not in listing["items"][0]
    assert listing["items"][1]["status"] == "excluded"
    assert listing["items"][1]["exclusion_reasons"] == ["not_read_only"]
    assert listing["items"][1]["input_schema"] is None
    available = (
        await client.get(f"{path}/tools", params={"q": "fixture", "status": "available"})
    ).json()
    assert (available["total"], available["available_total"], available["excluded_total"]) == (
        1,
        1,
        1,
    )
    assert [item["name"] for item in available["items"]] == [tool.name]
    excluded_listing = (
        await client.get(f"{path}/tools", params={"q": "fixture", "status": "excluded"})
    ).json()
    assert (
        excluded_listing["total"],
        excluded_listing["available_total"],
        excluded_listing["excluded_total"],
    ) == (1, 1, 1)
    assert [item["name"] for item in excluded_listing["items"]] == [excluded.name]
    invalid_status = await client.get(f"{path}/tools", params={"status": "unsupported"})
    assert invalid_status.status_code == 422
    obsolete = await client.put(
        f"{path}/tools/{tool.name}", json={"enabled": True}, headers=headers
    )
    assert obsolete.status_code in {404, 405}
    assert (await client.get(f"{api}/connections/unknown/tools")).status_code == 404
    assert (await client.delete(f"{path}/token", headers=headers)).status_code == 204

    issued = await client.post(f"{api}/mcp-tokens", json={"label": "Terminal"}, headers=headers)
    assert issued.status_code == 201
    record = issued.json()["record"]
    plaintext = issued.json()["token"]
    available = await client.get(f"{api}/mcp-tokens")
    assert available.json()["items"] == [record]
    assert plaintext not in available.text
    revoked = await client.delete(f"{api}/mcp-tokens/{record['id']}", headers=headers)
    assert revoked.status_code == 204
    assert (await client.get(f"{api}/mcp-tokens")).json()["items"][0]["revoked_at"]
    assert (
        await client.delete(f"{api}/mcp-tokens/{record['id']}", headers=headers)
    ).status_code == 204


async def test_api_redacts_secrets_and_authenticates_mutations(portal_fixture, monkeypatch, caplog):
    client, store, connectors, claims = portal_fixture
    await login(client, store, claims)
    csrf = client.cookies["__Host-codemode_csrf"]
    credential = "synthetic-sensitive-input"
    path = "/api/v1/connections/github/token"
    response = await client.put(path, json={"token": credential}, headers={"origin": PUBLIC})
    assert response.status_code == 403
    response = await client.put(path, json={"token": credential}, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 403
    headers = {"origin": PUBLIC, "X-CSRF-Token": csrf}
    invalid = await client.put(
        path, json={"token": credential, "malformed": credential}, headers=headers
    )
    assert invalid.status_code == 422
    assert invalid.json() == {"detail": "The request is invalid."}
    too_large = await client.put(path, json={"token": "a" * 70_000}, headers=headers)
    assert too_large.status_code == 413
    monkeypatch.setattr(connectors, "set_token", AsyncMock(side_effect=ConnectorError(credential)))
    rejected = await client.put(path, json={"token": credential}, headers=headers)
    assert rejected.status_code == 422
    assert credential not in rejected.text
    monkeypatch.setattr(connectors, "set_token", AsyncMock(side_effect=RuntimeError(credential)))
    failed = await client.put(path, json={"token": credential}, headers=headers)
    assert failed.status_code == 500
    assert credential not in failed.text
    assert credential not in caplog.text


async def test_api_catalogue_admin_has_metadata_and_revision_guards(portal_fixture, monkeypatch):
    client, store, connectors, claims = portal_fixture
    store.user.is_admin = True
    await login(client, store, claims)
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    path = "/api/v1/admin/connectors"
    configuration = {
        "label": "Inventory",
        "description": "Fixture connector",
        "tags": ["operations"],
        "allowed_tools": [{"name": "read"}],
        "enabled": False,
    }
    draft = SimpleNamespace(
        id="inventory",
        namespace="inventory",
        profile_id="primary",
        revision=1,
        archived=False,
        authentication=None,
        **configuration,
    )
    profile = SimpleNamespace(
        id="primary",
        label="Inventory profile",
        namespace="inventory",
        description="",
        tags=(),
        allowed_tools=[{"name": "read"}],
        credential_mode="personal",
        endpoint="https://inventory.example.test",
        outbound_header="Authorization",
        tls_material_available=None,
        private_value="fixture-never-returned",
    )
    create = AsyncMock(return_value=draft)
    edit = AsyncMock(side_effect=CatalogConflictError("private conflict"))
    delete = AsyncMock()
    probe = AsyncMock(return_value=SimpleNamespace(status="ready", tools=("inventory___read",)))
    for method, value in {
        "admin_catalog": AsyncMock(return_value=(draft,)),
        "approved_profiles": Mock(return_value=(profile,)),
        "create_connector": create,
        "update_connector": edit,
        "delete_connector": delete,
        "test_catalog_connector": probe,
    }.items():
        monkeypatch.setattr(connectors, method, value, raising=False)
    accounts = AsyncMock(
        return_value=(
            [
                SimpleNamespace(
                    principal_id=store.user.id,
                    display_name="Test admin",
                    configured=True,
                    enabled=False,
                    status="unavailable",
                    account_type="oidc",
                    login=None,
                )
            ],
            1,
            1,
        )
    )
    monkeypatch.setattr(store, "connector_accounts_page", accounts, raising=False)
    catalog = await client.get(path)
    assert catalog.status_code == 200
    assert catalog.json()["profiles"][0]["endpoint"] == "https://inventory.example.test"
    assert "fixture-never-returned" not in catalog.text
    body = configuration | {
        "connector_id": "inventory",
        "namespace": "inventory",
        "profile_id": "primary",
    }
    created = await client.post(path, json=body, headers=headers)
    assert created.status_code == 201
    assert created.json()["id"] == "inventory"
    edit_body = configuration | {"expected_revision": 1}
    conflict = await client.put(f"{path}/inventory", json=edit_body, headers=headers)
    assert conflict.status_code == 409
    assert "private conflict" not in conflict.text
    edit.side_effect = None
    edit.return_value = SimpleNamespace(**(vars(draft) | {"revision": 2}))
    edited = await client.put(f"{path}/inventory", json=edit_body, headers=headers)
    assert edited.json()["revision"] == 2
    create.side_effect = CatalogValidationError("private validation")
    invalid = await client.post(path, json=body, headers=headers)
    assert invalid.status_code == 422
    assert "private validation" not in invalid.text
    create.side_effect = CatalogNotFoundError("private missing profile")
    missing = await client.post(path, json=body, headers=headers)
    assert missing.status_code == 404
    assert "private missing profile" not in missing.text
    users = await client.get(f"{path}/inventory/users")
    assert users.json()["items"][0]["configured"] is True
    assert users.json()["items"][0]["enabled"] is False
    assert (await client.get(f"{path}/missing/users")).status_code == 404
    tested = await client.post(f"{path}/inventory/test", headers=headers)
    assert tested.json() == {"status": "ready", "tools": ["inventory___read"]}
    deleted = await client.delete(f"{path}/inventory?expected_revision=2", headers=headers)
    assert deleted.status_code == 204
    delete.assert_awaited_once_with(store.user.id, "inventory", expected_revision=2)
    monkeypatch.setattr(connectors, "approved_profiles", Mock(return_value=()))
    assert (await client.get(f"{path}/inventory/users")).status_code == 404


async def test_api_user_catalog_lists_safe_metadata_only_for_admins(portal_fixture, monkeypatch):
    client, store, _, claims = portal_fixture
    item = {
        "id": "p-inventory",
        "label": "Personal inventory",
        "description": "Fixture connector",
        "tags": ["operations"],
        "icon": "terminal",
        "archived": False,
        "enabled": False,
        "owner_id": str(store.other.id),
        "owner_name": "Test owner",
        "owner_email": "owner@example.test",
    }
    read = AsyncMock(return_value=[item | {"endpoint": "https://fixture-hidden.test/mcp"}])
    monkeypatch.setattr(store, "user_catalog_entries", read, raising=False)
    path = "/api/v1/admin/user-connectors"

    assert (await client.get(path)).status_code == 401
    await login(client, store, claims)
    assert (await client.get(path)).status_code == 403
    read.assert_not_called()

    store.user.is_admin = True
    response = await client.get(path)
    assert response.status_code == 200
    assert response.json() == {"items": [item]}
    read.assert_awaited_once_with()


async def test_api_admin_edits_private_catalog_configuration(portal_fixture, monkeypatch):
    client, store, connectors, claims = portal_fixture
    metadata = {
        "label": "Personal inventory",
        "description": "",
        "tags": (),
        "allowed_tools": [{"name": "read"}],
    }
    draft = SimpleNamespace(
        id="p-inventory",
        profile_id="",
        namespace="personal-inventory",
        revision=1,
        enabled=True,
        archived=False,
        endpoint="https://inventory.example.test/mcp",
        fixture_credential="hidden-credential",
        **metadata,
    )
    read = AsyncMock(return_value=draft)
    update = AsyncMock(return_value=SimpleNamespace(**(vars(draft) | {"revision": 2})))
    monkeypatch.setattr(connectors, "admin_user_connector", read, raising=False)
    monkeypatch.setattr(connectors, "update_private_connector", update, raising=False)
    path = "/api/v1/admin/user-connectors/p-inventory"
    payload = metadata | {"expected_revision": 1}

    assert (await client.get(path)).status_code == 401
    await login(client, store, claims)
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    assert (await client.get(path)).status_code == 403
    assert (await client.put(path, headers=headers, json=payload)).status_code == 403
    read.assert_not_called()
    update.assert_not_called()

    store.user.is_admin = True
    response = await client.get(path)
    assert response.status_code == 200
    assert response.json()["endpoint"] == draft.endpoint
    assert "hidden-credential" not in response.text
    read.assert_awaited_once_with(store.user.id, draft.id)

    assert (await client.put(path, headers={"origin": PUBLIC}, json=payload)).status_code == 403
    injected = payload | {"credentials": {"token": "hidden-credential"}, "enabled": True}
    assert (await client.put(path, headers=headers, json=injected)).status_code == 422
    connection = {"endpoint": PUBLIC, "use_deployment_profile": False}
    refused = await client.put(path, headers=headers, json=payload | {"connection": connection})
    assert refused.status_code == 422
    assert refused.json()["code"] == "portal_url_is_not_mcp"
    update.assert_not_called()
    assert (await client.delete(path, headers=headers)).status_code == 405

    connection["endpoint"] = "https://inventory.example.test/new"
    response = await client.put(
        path, headers=headers, json=payload | {"connection": connection, "reset_access": True}
    )
    assert response.status_code == 200
    assert response.json()["revision"] == 2
    assert update.await_args.args == (store.user.id, draft.id)
    assert update.await_args.kwargs["as_administrator"] is True
    assert update.await_args.kwargs["reset_access"] is True
    assert update.await_args.kwargs["connection"].endpoint == connection["endpoint"]


@pytest.mark.parametrize("admin", [False, True], ids=["private", "admin"])
@pytest.mark.parametrize(
    "rejection",
    [
        (
            "https://inventory.example.test/mcp?token=fixture-never-disclosed",
            "invalid_mcp_endpoint",
            "Enter the full MCP server URL, starting with http:// or https://.",
        ),
        (
            "http://inventory.example.test:8081/mcp",
            "endpoint_origin_not_approved",
            "This MCP server address is not approved.",
        ),
        (
            PUBLIC,
            "portal_url_is_not_mcp",
            "This is the Code Mode portal URL. Enter the URL of the MCP server to connect to.",
        ),
        (
            f"http://{urlsplit(PUBLIC).hostname}:443/",
            "portal_url_is_not_mcp",
            "This is the Code Mode portal URL. Enter the URL of the MCP server to connect to.",
        ),
    ],
    ids=["forbidden-query", "unapproved-origin", "portal-url", "portal-url-other-scheme"],
)
async def test_api_catalogue_create_reports_endpoint_rejections(
    portal_fixture, monkeypatch, caplog, admin, rejection
):
    endpoint, code, detail = rejection
    client, store, connectors, claims = portal_fixture
    store.user.is_admin = admin
    await login(client, store, claims)
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    database = Mock(spec=Database)
    catalog = PublishedCatalog(
        database,
        Manifest(
            version=1, upstreams=(), custom_endpoint_origins=("http://inventory.example.test",)
        ),
    )
    body = {
        "endpoint": endpoint,
        "label": "Inventory",
        "allowed_tools": [{"name": "read"}],
    }
    if admin:
        path = "/api/v1/admin/connectors"
        body |= {"connector_id": "inventory", "namespace": "inventory"}
        monkeypatch.setattr(connectors, "create_connector", catalog.create_connector, raising=False)
    else:
        path = "/api/v1/private-connectors"
        monkeypatch.setattr(
            connectors, "create_private_connector", catalog.create_private_connector, raising=False
        )

    response = await client.post(path, headers=headers, json=body)

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert response.json()["detail"].startswith(detail)
    assert endpoint not in response.text
    assert "fixture-never-disclosed" not in response.text
    assert "fixture-never-disclosed" not in caplog.text
    database.transaction.assert_not_called()


@pytest.mark.parametrize(
    "rejection",
    [
        (
            "https://inventory.example.test/other/mcp",
            "primary",
            "endpoint_profile_mismatch",
            "The endpoint does not match the selected profile.",
        ),
        (
            "https://inventory.example.test/mcp",
            None,
            "endpoint_profile_required",
            "Choose a connection profile for this endpoint.",
        ),
        (
            "https://inventory.example.test/mcp",
            "missing",
            "endpoint_profile_not_approved",
            "The selected connection profile is not approved.",
        ),
        (
            "https://inventory.example.test/mcp?token=fixture-only",
            "primary",
            "invalid_mcp_endpoint",
            "Enter the full MCP server URL, starting with http:// or https://.",
        ),
    ],
    ids=["profile-mismatch", "profile-required", "profile-not-approved", "invalid-endpoint"],
)
async def test_api_catalogue_create_reports_profile_rejections(
    portal_fixture, monkeypatch, rejection
):
    endpoint, profile_id, code, detail = rejection
    client, store, connectors, claims = portal_fixture
    store.user.is_admin = True
    await login(client, store, claims)
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    database = Mock(spec=Database)
    profile = Upstream.model_validate(
        {
            "id": "primary",
            "namespace": "primary",
            "url": "https://inventory.example.test/mcp",
            "allowed_tools": [{"name": "read"}],
        }
    )
    secondary = profile.model_copy(update={"id": "secondary", "namespace": "secondary"})
    catalog = PublishedCatalog(database, Manifest(version=1, upstreams=(profile, secondary)))
    monkeypatch.setattr(connectors, "create_connector", catalog.create_connector, raising=False)
    body = {
        "endpoint": endpoint,
        "profile_id": profile_id,
        "connector_id": "inventory",
        "label": "Inventory",
        "namespace": "inventory",
        "allowed_tools": [{"name": "read"}],
    }

    response = await client.post("/api/v1/admin/connectors", headers=headers, json=body)

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert response.json()["detail"].startswith(detail)
    assert endpoint not in response.text
    database.transaction.assert_not_called()


@pytest.mark.parametrize("admin", [False, True], ids=["private", "admin"])
async def test_api_catalogue_edit_checks_portal_root_before_catalog_allowlist(
    portal_fixture, monkeypatch, admin
):
    client, store, connectors, claims = portal_fixture
    store.user.is_admin = admin
    await login(client, store, claims)
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    database = MagicMock(spec=Database)
    catalog_store = AsyncMock()
    database.transaction.return_value.__aenter__.return_value = catalog_store
    catalog_store.lock_private_owner.return_value = True
    catalog_store.lock_catalog_definition.return_value = (
        SimpleNamespace(
            connector_id="inventory",
            namespace="inventory",
            revision=1,
            archived=False,
            label="Inventory",
            description="",
            icon=None,
            tags=(),
            allowed_tools=[{"name": "read"}],
        ),
        SimpleNamespace(owner_id=None if admin else store.user.id),
    )
    catalog = PublishedCatalog(
        database,
        Manifest(
            version=1, upstreams=(), custom_endpoint_origins=("https://inventory.example.test",)
        ),
    )
    body = {
        "expected_revision": 1,
        "label": "Inventory",
        "allowed_tools": [{"name": "read"}],
    }
    if admin:
        path = "/api/v1/admin/connectors/inventory"
        body["enabled"] = False
        monkeypatch.setattr(connectors, "update_connector", catalog.update_connector, raising=False)
    else:
        path = "/api/v1/private-connectors/inventory"
        monkeypatch.setattr(
            connectors, "update_private_connector", catalog.update_private_connector, raising=False
        )

    connection = {"endpoint": PUBLIC, "use_deployment_profile": False}
    rejected = await client.put(path, headers=headers, json=body | {"connection": connection})
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "portal_url_is_not_mcp"
    database.transaction.assert_not_called()

    connection["endpoint"] = f"{PUBLIC}/other/mcp"
    unapproved = await client.put(path, headers=headers, json=body | {"connection": connection})
    assert unapproved.status_code == 422
    assert unapproved.json()["code"] == "endpoint_origin_not_approved"
    database.transaction.assert_called_once()
    catalog_store.replace_catalog_definition.assert_not_awaited()


async def test_api_private_catalog_uses_the_signed_in_account(portal_fixture, monkeypatch):
    client, store, connectors, claims = portal_fixture
    path = "/api/v1/private-connectors"
    assert (await client.get(path)).status_code == 401
    await login(client, store, claims)
    owner = store.user.id
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    configuration = {
        "label": "Private inventory",
        "allowed_tools": [{"name": "read"}],
    }
    draft = SimpleNamespace(
        id="personal-inventory",
        namespace="personal-inventory",
        profile_id="",
        revision=1,
        description="",
        tags=(),
        archived=False,
        enabled=True,
        endpoint="https://inventory.example.test/mcp",
        **configuration,
    )
    list_owned = AsyncMock(return_value=(draft,))
    create = AsyncMock(return_value=draft)
    update = AsyncMock(return_value=draft)
    remove = AsyncMock()
    probe = AsyncMock(
        return_value=SimpleNamespace(status="ready", tools=("personal-inventory___read",))
    )
    for method, value in {
        "private_catalog": list_owned,
        "create_private_connector": create,
        "update_private_connector": update,
        "delete_private_connector": remove,
        "test_private_connector": probe,
    }.items():
        monkeypatch.setattr(connectors, method, value, raising=False)

    body = {**configuration, "endpoint": draft.endpoint}
    assert (await client.post(path, headers={"origin": PUBLIC}, json=body)).status_code == 403
    injected = await client.post(path, headers=headers, json=body | {"owner_id": str(uuid4())})
    assert injected.status_code == 422
    create.assert_not_awaited()
    assert (await client.post(path, headers=headers, json=body)).status_code == 201
    assert create.await_args.args == (owner,)
    assert create.await_args.kwargs["tags"] == ("personal",)
    assert (await client.post(path, headers=headers, json=body | {"tags": []})).status_code == 201
    assert create.await_args.kwargs["tags"] == ()
    assert (await client.get(path)).json()["items"][0]["id"] == draft.id
    list_owned.assert_awaited_once_with(owner)
    assert (await client.get(f"{path}/missing")).status_code == 404
    assert (await client.get(f"{path}/{draft.id}")).json()["endpoint"] == draft.endpoint
    selected = f"{path}/{draft.id}"
    assert (await client.post(f"{selected}/test", headers=headers)).json()["status"] == "ready"
    probe.assert_awaited_once_with(owner, draft.id)
    changed = await client.put(
        selected, headers=headers, json=configuration | {"expected_revision": 1}
    )
    assert changed.status_code == 200
    assert update.await_args.args == (owner, draft.id)
    assert update.await_args.kwargs["tags"] == ()
    assert (
        await client.delete(selected, headers=headers, params={"expected_revision": 1})
    ).status_code == 204
    remove.assert_awaited_once_with(owner, draft.id, expected_revision=1)


async def test_api_reserved_connector_identifier_has_a_safe_error(portal_fixture, monkeypatch):
    client, store, connectors, claims = portal_fixture
    store.user.is_admin = True
    await login(client, store, claims)
    monkeypatch.setattr(
        connectors,
        "create_connector",
        AsyncMock(side_effect=CatalogIdentifierConflictError("private conflict")),
        raising=False,
    )
    reserved = await client.post(
        "/api/v1/admin/connectors",
        json={
            "connector_id": "inventory",
            "namespace": "inventory",
            "profile_id": "primary",
            "label": "Inventory",
            "allowed_tools": [{"name": "read"}],
        },
        headers={"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]},
    )
    assert reserved.status_code == 409
    assert reserved.json() == {
        "detail": "That MCP ID or tool namespace is reserved. Choose another."
    }


async def test_api_user_deletion_requires_admin_and_csrf(portal_fixture):
    client, store, _, claims = portal_fixture
    store.user.is_admin = True
    await login(client, store, claims)
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    users = "/api/v1/admin/users"
    path = f"{users}/{store.other.id}"
    assert (await client.delete(path, headers={"origin": PUBLIC})).status_code == 403
    conflict = await client.delete(f"{users}/{store.user.id}", headers=headers)
    assert conflict.status_code == 409
    missing = await client.delete(f"{users}/{uuid4()}", headers=headers)
    assert missing.status_code == 404
    removed = await client.delete(path, headers=headers)
    assert removed.status_code == 204
    assert (await client.get(users)).json()["total"] == 1
    assert (await client.delete(path, headers=headers)).status_code == 404
    assert (store.user.id, "admin.account.delete") in store.events


async def test_portal_removes_audit_mappings_and_suspension_routes(portal_fixture):
    client, store, _, claims = portal_fixture
    store.user.is_admin = True
    await login(client, store, claims)
    for path in ("/api/v1/admin/audit", "/api/v1/admin/trusted-identities", "/admin/mappings"):
        assert (await client.get(path)).status_code == 404
    suspension_path = f"/api/v1/admin/users/{store.other.id}/suspension"
    assert (await client.patch(suspension_path, json={"suspended": True})).status_code == 404


async def test_api_admin_rechecks_actor_and_redacts_database_errors(portal_fixture, monkeypatch):
    client, store, _, claims = portal_fixture
    store.user.is_admin = True
    await login(client, store, claims)
    path = "/api/v1/admin/users"
    headers = {"origin": PUBLIC, "X-CSRF-Token": client.cookies["__Host-codemode_csrf"]}
    monkeypatch.setattr(store, "lock_administrator", AsyncMock(side_effect=AccountForbiddenError))
    changed = await client.delete(f"{path}/{store.other.id}", headers=headers)
    assert changed.status_code == 403
    assert store.other.id not in store.deleted_accounts
    hidden = "private database diagnostic"
    monkeypatch.setattr(
        store, "list_principals_page", AsyncMock(side_effect=SQLAlchemyError(hidden))
    )
    result = await client.get(path)
    assert result.status_code == 503
    assert hidden not in result.text
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["vary"] == "Cookie"


@pytest.mark.parametrize("changed", [True, False])
def test_portal_bootstrap_cli_does_not_log_credentials(monkeypatch, tmp_path, capsys, changed):
    principal_id = uuid4()
    store = SimpleNamespace(
        bootstrap_admin=AsyncMock(return_value=(SimpleNamespace(id=principal_id), changed)),
        audit=AsyncMock(),
    )
    close = AsyncMock()

    @asynccontextmanager
    async def transaction():
        yield store

    dsn = "postgresql://test:test@db/test"
    path = tmp_path / "database-url"
    path.write_text(dsn, encoding="utf-8")
    database = Mock(return_value=SimpleNamespace(transaction=transaction, close=close))
    monkeypatch.setattr(bootstrap_admin, "Database", database)
    monkeypatch.setenv("CODEMODE_DATABASE_URL_FILE", str(path))
    bootstrap_admin.main(["--issuer", ISSUER, "--subject", "test-user"])
    database.assert_called_once_with(dsn)
    close.assert_awaited_once()
    store.bootstrap_admin.assert_awaited_once_with(ISSUER, "test-user")
    if changed:
        store.audit.assert_awaited_once_with(
            None, "admin.account.bootstrap", target_principal_id=principal_id
        )
    else:
        store.audit.assert_not_awaited()
    output = capsys.readouterr()
    assert "Administrator" in output.out
    assert dsn not in output.out + output.err


async def test_portal_health_and_untrusted_host(portal_fixture):
    client, store, _, _ = portal_fixture
    assert (await client.get("/health/live")).json() == {"status": "ok"}
    assert (await client.get("/health/ready")).json() == {"status": "ready"}
    store.ready = False
    assert (await client.get("/health/ready")).status_code == 503
    assert (await client.get("/", headers={"host": "different.example.test"})).status_code == 400


@pytest.fixture
def portal_env(monkeypatch, tmp_path):
    env_values = {
        "PORTAL_PUBLIC_URL": PUBLIC,
        "PORTAL_MCP_URL": "https://mcp.example.test/mcp",
        "PORTAL_BIND_PORT": "8888",
        "OIDC_ISSUER": ISSUER,
        "OIDC_CLIENT_ID": "portal-client",
    }
    for name, value in env_values.items():
        monkeypatch.setenv(name, value)
    secret_values = {
        "OIDC_CLIENT_SECRET_FILE": "synthetic-oidc-secret",
        "CODEMODE_DATABASE_URL_FILE": "postgresql://db/codemode",
        "CODEMODE_FERNET_KEYRING_FILE": "{}",
    }
    for name, value in secret_values.items():
        path = tmp_path / name.lower()
        path.write_text(value)
        monkeypatch.setenv(name, str(path))


@pytest.mark.usefixtures("portal_env")
def test_portal_cli_builds_uvicorn_and_closes_database(monkeypatch):
    calls = {}

    class FakeDatabase:
        def __init__(self, url, keyring):
            calls["db"] = (url, keyring)

        async def close(self):
            calls["closed"] = True

    class FakeServer:
        def __init__(self, config):
            calls["port"] = config.port
            calls["app"] = config.app

        async def serve(self):
            calls["served"] = True

    monkeypatch.setattr(portal_cli, "Database", FakeDatabase)
    monkeypatch.setattr(
        portal_cli, "FernetKeyring", SimpleNamespace(from_file=lambda file: file.read_text())
    )
    monkeypatch.setattr(portal_cli, "load_manifest", lambda _: "manifest")

    def connectors(_db, _manifest, *, persistent_catalog):
        assert persistent_catalog
        return PortalConnectors()

    monkeypatch.setattr(portal_cli, "ConnectorService", connectors)
    monkeypatch.setattr(portal_cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(portal_cli, "configure_logging", lambda: None)
    portal_cli.main()
    assert calls["db"] == ("postgresql://db/codemode", "{}")
    assert calls["port"] == 8888
    assert calls["served"]
    assert calls["closed"]
    assert calls["app"].state.portal.settings.oidc_client_id == "portal-client"


@pytest.mark.usefixtures("portal_env")
def test_portal_cli_missing_secret_fails_cleanly(monkeypatch, tmp_path):
    secret = tmp_path / "empty"
    secret.write_text("")
    monkeypatch.setenv("OIDC_CLIENT_SECRET_FILE", str(secret))
    monkeypatch.setattr(portal_cli, "configure_logging", lambda: None)
    with pytest.raises(SystemExit) as failure:
        portal_cli.main()
    assert failure.value.code == 2


@pytest.mark.usefixtures("portal_env")
def test_portal_production_requires_https(monkeypatch):
    monkeypatch.setenv("PORTAL_PUBLIC_URL", "http://localhost:8080")
    with pytest.raises(ValidationError, match="invalid configured endpoint URL"):
        PortalSettings()
    monkeypatch.setenv("PORTAL_DEMO", "true")
    assert not PortalSettings().secure_cookies
