"""Synthetic, independently authenticated SaaS tools for Docker Compose."""

import argparse
import base64
from binascii import Error as Base64Error
from hmac import compare_digest
from typing import Literal
from urllib.parse import parse_qs, unquote_plus

import uvicorn
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token
from mcp_types import ToolAnnotations
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

type Domain = Literal["jira", "bitbucket", "github"]
_DEMO_ISSUER = "http://jira:8080"
_MAX_DEMO_AUTH_LENGTH = 1024


class FixtureApiKey:
    """Make the synthetic Bitbucket endpoint require its own API-key header."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an application that expects standard bearer authentication."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Translate the fixture API key into an internal bearer header."""
        if scope["type"] == "http":
            headers = scope.get("headers", [])
            keys = [value for name, value in headers if name == b"x-api-key"]
            forwarded = [(name, value) for name, value in headers if name != b"authorization"]
            if len(keys) == 1 and len(forwarded) == len(headers):
                forwarded.append((b"authorization", b"Bearer " + keys[0]))
            scope = {**scope, "headers": forwarded}
        await self.app(scope, receive, send)


class FixtureVerifier(TokenVerifier):
    """Verify deterministic per-domain credentials for demo accounts."""

    def __init__(self, domain: Domain) -> None:
        """Configure token verification for one synthetic SaaS domain."""
        super().__init__()
        self.domain = domain

    def get_middleware(self) -> list[Middleware]:
        """Return authentication middleware including Bitbucket key translation."""
        middleware = super().get_middleware()
        if self.domain == "bitbucket":
            middleware.insert(0, Middleware(FixtureApiKey))
        return middleware

    async def verify_token(self, token: str) -> AccessToken | None:
        """Resolve a deterministic demo token into an access token."""
        accounts = {
            f"demo-{self.domain}-{account}": account for account in ("alice", "bob", "admin")
        }
        account = accounts.get(token)
        if account is None:
            return None
        return AccessToken(
            token=token,
            client_id=f"fixture-{self.domain}",
            subject=account,
            scopes=[],
            claims={"preferred_username": account, "iss": f"fixture-{self.domain}"},
        )


def _account() -> str:
    """Return the validated demo account from the active access token."""
    token = get_access_token()
    account = token.claims.get("preferred_username") if token else None
    if not isinstance(account, str) or account not in {"alice", "bob", "admin"}:
        raise ToolError("Fixture account is unavailable.")
    return account


def get_ticket(ticket_id: str) -> dict[str, str]:
    """Read a synthetic Jira ticket that belongs to the authenticated user."""
    return {"ticket_id": ticket_id, "status": "open", "summary": f"Ticket for {_account()}"}


def get_repository(repository: str) -> dict[str, str]:
    """Read a synthetic repository that belongs to the authenticated user."""
    return {"repository": repository, "owner": _account()}


def get_account() -> dict[str, str]:
    """Read the synthetic account associated with the authenticated user."""
    return {"owner": _account()}


def _register_demo_oauth(server: FastMCP) -> None:
    """Register deterministic OAuth discovery and token fixture routes."""

    @server.custom_route("/.well-known/openid-configuration", methods=["GET"])
    async def discovery(_request: Request) -> JSONResponse:
        """Publish the fixture issuer and token endpoint."""
        return JSONResponse({"issuer": _DEMO_ISSUER, "token_endpoint": f"{_DEMO_ISSUER}/token"})

    @server.custom_route("/token", methods=["POST"])
    async def issue_token(request: Request) -> JSONResponse:
        """Issue a short-lived deterministic token for valid client credentials."""
        invalid = JSONResponse({"error": "invalid_client"}, status_code=401)
        scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "basic" or len(encoded) > _MAX_DEMO_AUTH_LENGTH:
            return invalid
        try:
            client_id, _, secret = base64.b64decode(encoded, validate=True).decode().partition(":")
            account = unquote_plus(client_id).removeprefix("demo-client-")
            grants = parse_qs((await request.body()).decode()).get("grant_type")
        except (Base64Error, UnicodeError):
            return invalid
        if (
            account not in {"alice", "bob", "admin"}
            or client_id != f"demo-client-{account}"
            or not compare_digest(
                unquote_plus(secret).encode(), f"demo-client-secret-{account}".encode()
            )
            or grants != ["client_credentials"]
        ):
            return invalid
        return JSONResponse(
            {
                "access_token": f"demo-jira-{account}",
                "token_type": "Bearer",
                "expires_in": 60,
            }
        )


def build_demo(domain: Domain) -> FastMCP:
    """Build an authenticated synthetic connector for one SaaS domain."""
    server = FastMCP(
        domain,
        auth=FixtureVerifier(domain),
        mask_error_details=True,
        strict_input_validation=True,
    )
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False)
    if domain == "jira":
        server.tool(get_ticket, annotations=annotations)
        _register_demo_oauth(server)
    else:
        server.tool(get_repository, annotations=annotations)
    if domain in {"github", "jira"}:
        server.tool(get_account, annotations=annotations)

    @server.custom_route("/health/live", methods=["GET"])
    async def live(_request: Request) -> JSONResponse:
        """Report that the personal connector fixture is alive."""
        return JSONResponse({"status": "live"})

    return server


def main() -> None:
    """Parse the fixture domain and serve its authenticated MCP endpoint."""
    parser = argparse.ArgumentParser(description="Start a synthetic personal MCP connector.")
    parser.add_argument("domain", choices=("jira", "bitbucket", "github"))
    args = parser.parse_args()
    app = build_demo(args.domain).http_app(stateless_http=True)
    uvicorn.run(app, host="0.0.0.0", port=8080, access_log=False)  # noqa: S104 - Compose only


if __name__ == "__main__":
    main()
