from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx2 import ASGITransport, AsyncClient, MockTransport, Response

from code_mode_gateway.portal.app import build_app
from code_mode_gateway.portal.http import Portal
from code_mode_gateway.portal.oidc import OIDCClient, OIDCError
from code_mode_gateway.portal.settings import PortalSettings


@pytest.fixture
def web_distribution(tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "portal.js").write_text("window.portalFixture = true;", encoding="utf-8")
    (tmp_path / "index.html").write_text(
        '<main id="vue-fixture"></main><script src="/assets/portal.js"></script>',
        encoding="utf-8",
    )
    return tmp_path


def portal_services(directory):
    return Portal(
        settings=SimpleNamespace(
            origin="https://portal.example.test",
            secure_cookies=True,
            portal_demo=False,
            portal_frontend_dir=directory,
        ),
        database=SimpleNamespace(check=AsyncMock()),
        oidc=None,
        connectors=None,
    )


async def test_vue_shell_and_api_share_origin_without_shadowing_service_routes(web_distribution):
    services = portal_services(web_distribution)
    app = build_app(services)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=services.settings.origin
    ) as client:
        for path in (
            "/",
            "/connexions",
            "/connexions/git/outils",
            "/acces-mcp",
            "/usage",
            "/administration/users",
        ):
            page = (await client.get(path)).raise_for_status()
            assert "vue-fixture" in page.text
            assert page.headers["strict-transport-security"] == "max-age=31536000"
        script = (await client.get("/assets/portal.js")).raise_for_status()
        assert script.text == "window.portalFixture = true;"
        session = (await client.get("/api/v1/session")).raise_for_status()
        assert session.json()["user"] is None
        assert session.headers.get_list("cache-control") == ["no-store"]
        assert "Cookie" in session.headers["vary"]
        assert (await client.get("/api/v1/admin/users")).status_code == 401
        assert (await client.get("/mcp")).status_code == 404
        callback = await client.get("/auth/callback")
        assert callback.status_code == 400
        assert callback.headers["referrer-policy"] == "no-referrer"
        assert (await client.get("/health/ready")).json() == {"status": "ready"}
        services.database.check.side_effect = RuntimeError("internal database detail")
        outage = await client.get("/health/ready")
        assert outage.status_code == 503
        assert outage.json() == {"status": "unavailable"}


def test_configured_vue_distribution_requires_an_entry_point(tmp_path):
    with pytest.raises(ValueError, match=r"no index\.html"):
        build_app(portal_services(tmp_path))


@pytest.fixture
def oidc_settings():
    return PortalSettings(
        portal_public_url="https://portal.example.test",
        portal_mcp_url="https://mcp.example.test/mcp",
        oidc_issuer="https://login.example.test/realm",
        oidc_client_id="portal",
        oidc_client_secret_file=Path("/run/secrets/oidc"),
        codemode_database_url_file=Path("/run/secrets/database"),
        codemode_fernet_keyring_file=Path("/run/secrets/fernet"),
    )


@pytest.mark.parametrize(
    ("issuer", "authorization_endpoint"),
    [
        ("https://unknown.example.test", "https://login.example.test/authorize"),
        ("https://login.example.test/realm", "http://login.example.test/authorize"),
    ],
)
async def test_oidc_discovery_rejects_mismatched_issuer_and_insecure_endpoint(
    oidc_settings, issuer, authorization_endpoint
):
    def oidc_metadata(request):
        assert request.url.path == "/realm/.well-known/openid-configuration"
        return Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": authorization_endpoint,
                "token_endpoint": "https://login.example.test/token",
                "jwks_uri": "https://login.example.test/keys",
            },
        )

    sample = "synthetic-web-authorization"
    async with AsyncClient(transport=MockTransport(oidc_metadata)) as http:
        oidc = OIDCClient(oidc_settings, http, sample)
        with pytest.raises(OIDCError, match="discovery failed"):
            await oidc.authorization_url(state="state", verifier="verifier", nonce="nonce")


async def test_explicit_oidc_endpoints_reject_a_non_string_token_before_jwks(oidc_settings):
    settings = oidc_settings.model_copy(
        update={
            "oidc_authorization_url": "https://login.example.test/authorize",
            "oidc_token_url": "https://login.example.test/token",
            "oidc_jwks_url": "https://login.example.test/keys",
        }
    )

    def invalid_id_token(request):
        assert request.method == "POST"
        assert request.url.path == "/token"
        return Response(200, json={"id_token": ["invalid"]})

    sample = "synthetic-web-authorization"
    async with AsyncClient(transport=MockTransport(invalid_id_token)) as http:
        oidc = OIDCClient(settings, http, sample)
        with pytest.raises(OIDCError, match="exchange failed"):
            await oidc.exchange(code="code", verifier="verifier", nonce_digest=b"test")
