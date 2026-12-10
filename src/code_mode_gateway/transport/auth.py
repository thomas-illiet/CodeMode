"""Authenticate bearer and mutually trusted MCP transport identities."""

from __future__ import annotations

import re
from contextvars import ContextVar
from typing import TYPE_CHECKING
from uuid import UUID

from fastmcp.server.auth import AccessToken, TokenVerificationError, TokenVerifier
from fastmcp.server.dependencies import get_access_token
from starlette.responses import JSONResponse

from code_mode_gateway.catalog.access import BearerPrincipal, RequestPrincipal, TrustedPrincipal
from code_mode_gateway.persistence import MCP_TOOL_SCOPE

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

    from code_mode_gateway.persistence import Database

_SUBJECT_HEADER = b"x-codemode-subject"
_AUTHORIZATION_HEADER = b"authorization"
_SUBJECT = re.compile(rb"[A-Za-z0-9][A-Za-z0-9._:@-]{0,254}")
_trusted_principal: ContextVar[TrustedPrincipal | None] = ContextVar(
    "trusted_mcp_principal", default=None
)


class GatewayAuthority(TokenVerifier):
    """Verify locally issued bearer tokens or resolve a trusted proxy's subject."""

    def __init__(self, database: Database, *, trusted_source: str | None = None) -> None:
        """Configure token verification and an optional trusted identity source."""
        super().__init__(required_scopes=[MCP_TOOL_SCOPE])
        self.database = database
        self.trusted_source = trusted_source

    async def verify_token(self, token: str) -> AccessToken | None:
        """Verify a locally issued MCP bearer token against persistent state."""
        if self.trusted_source is not None:
            return None
        try:
            async with self.database.transaction() as store:
                verified = await store.verify_mcp_token(token)
        except Exception:  # noqa: BLE001 - handle verification outages outside FastMCP
            raise TokenVerificationError("MCP authentication unavailable.") from None
        if verified is None:
            return None
        return AccessToken(
            token=token,
            client_id=str(verified.id),
            scopes=[verified.scope],
            expires_at=int(verified.expires_at.timestamp()),
            subject=str(verified.principal_id),
        )

    async def trusted_principal(self, subject: str) -> TrustedPrincipal | None:
        """Resolve an active principal mapped to a trusted external subject."""
        source = self.trusted_source
        if source is None:
            return None
        try:
            async with self.database.transaction() as store:
                principal = await store.find_trusted_principal(source, subject)
        except Exception:  # noqa: BLE001 - handle verification outages outside FastMCP
            raise TokenVerificationError("MCP authentication unavailable.") from None
        if principal is not None and principal.suspended_at is None:
            return TrustedPrincipal(principal.id, source, subject)
        return None

    def principal(self) -> RequestPrincipal | None:
        """Return the authenticated principal bound to the current request."""
        if self.trusted_source is not None:
            trusted = _trusted_principal.get()
            return (
                trusted if trusted is not None and trusted.source == self.trusted_source else None
            )
        token = get_access_token()
        if token is not None and token.subject is not None and MCP_TOOL_SCOPE in token.scopes:
            return BearerPrincipal(UUID(token.subject), UUID(token.client_id))
        return None

    async def is_current(self, principal: RequestPrincipal) -> bool:
        """Return whether a principal's token or trusted mapping remains valid."""
        if isinstance(principal, TrustedPrincipal):
            return await self.trusted_principal(principal.subject) == principal
        if self.trusted_source is not None:
            return False
        async with self.database.transaction() as store:
            return await store.verify_mcp_token_id(principal.user_id, principal.token_id)


class GatewayIdentityMiddleware:
    """Apply the selected transport identity to MCP requests only."""

    def __init__(self, app: ASGIApp, *, authority: GatewayAuthority) -> None:
        """Wrap an ASGI application with the configured gateway authority."""
        self.app = app
        self.authority = authority

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply identity validation only to the MCP HTTP endpoint."""
        if scope["type"] != "http" or scope["path"].rstrip("/") != "/mcp":
            await self.app(scope, receive, send)
            return

        try:
            await self._handle_mcp(scope, receive, send)
        except TokenVerificationError:
            await JSONResponse({"status": "authentication_unavailable"}, 503)(scope, receive, send)

    async def _handle_mcp(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Validate MCP authentication headers and bind any trusted principal."""
        headers = scope.get("headers", [])
        subjects = [value for name, value in headers if name.lower() == _SUBJECT_HEADER]
        authorization_count = sum(name.lower() == _AUTHORIZATION_HEADER for name, _ in headers)
        if self.authority.trusted_source is None:
            if subjects or authorization_count > 1:
                await JSONResponse({"status": "invalid_authentication"}, 400)(scope, receive, send)
            else:
                await self.app(scope, receive, send)
            return

        if (
            scope.get("scheme") != "https"
            or authorization_count
            or len(subjects) != 1
            or not _SUBJECT.fullmatch(subjects[0])
        ):
            await JSONResponse({"status": "invalid_authentication"}, 401)(scope, receive, send)
            return
        principal = await self.authority.trusted_principal(subjects[0].decode("ascii"))
        if principal is None:
            await JSONResponse({"status": "invalid_authentication"}, 401)(scope, receive, send)
            return
        context_token = _trusted_principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            _trusted_principal.reset(context_token)
