"""Expose browser-session and MCP-token lifecycle APIs."""

from datetime import UTC, datetime
from typing import Never
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from starlette.exceptions import HTTPException

from code_mode_gateway.persistence import MAX_MCP_TOKEN_LIFETIME, Principal
from code_mode_gateway.portal.api.dependencies import (
    Member,
    MemberWrite,
    require_service_account_login,
    service_account_login_enabled,
    user_view,
)
from code_mode_gateway.portal.api.schemas import (
    IssuedToken,
    IssueToken,
    ServiceAccountLogin,
    SessionView,
    TokenList,
    TokenView,
)
from code_mode_gateway.portal.http import identify, portal
from code_mode_gateway.portal.opencode import opencode_config
from code_mode_gateway.portal.passwords import verify_password
from code_mode_gateway.portal.security import (
    delete_cookie,
    new_browser_session,
    persist_browser_session,
    set_browser_session,
)

router = APIRouter()


async def _reject_service_account_login(request: Request, principal_id: UUID | None) -> Never:
    """Audit and reject a failed service-account login attempt."""
    app = portal(request)
    async with app.database.transaction() as store:
        principal = await store.get_principal(principal_id) if principal_id is not None else None
        await store.audit(
            principal.id if principal is not None else None,
            "portal.login",
            outcome="denied",
        )
    raise HTTPException(401, "Invalid login or password.")


@router.get("/session")
async def read_session(request: Request) -> SessionView:
    """Return the current browser identity and CSRF state, if authenticated."""
    browser = await identify(request)
    if browser is None:
        return SessionView(
            user=None,
            csrf_token=None,
            service_account_login_enabled=service_account_login_enabled(request),
        )
    return SessionView(
        user=user_view(browser.principal),
        csrf_token=browser.csrf,
        service_account_login_enabled=service_account_login_enabled(request),
    )


@router.post("/session", dependencies=[Depends(require_service_account_login)])
async def start_service_account_session(
    request: Request,
    response: Response,
    body: ServiceAccountLogin,
) -> SessionView:
    """Authenticate a service account and establish its browser session."""
    app = portal(request)
    async with app.database.transaction() as store:
        candidate = await store.service_account_login(body.login)
    password = body.password.get_secret_value()
    if candidate is None:
        await verify_password(None, password)
        await _reject_service_account_login(request, None)
    principal_id, password_hash = candidate
    verification = await verify_password(password_hash, password)
    if not verification.valid:
        await _reject_service_account_login(request, principal_id)

    grant = new_browser_session()
    principal: Principal | None = None
    async with app.database.transaction() as store:
        current = await store.lock_service_account_login(
            principal_id,
            password_hash,
            replacement_password_hash=verification.replacement_hash,
        )
        if current:
            principal = await store.get_principal(principal_id)
        if principal is not None and principal.account_type == "service_account":
            await persist_browser_session(store, request, app.settings, principal.id, grant)
        else:
            rejected = await store.get_principal(principal_id)
            await store.audit(
                rejected.id if rejected is not None else None,
                "portal.login",
                outcome="denied",
            )

    if principal is None or principal.account_type != "service_account":
        raise HTTPException(401, "Invalid login or password.")

    set_browser_session(response, app.settings, grant)
    return SessionView(
        user=user_view(principal),
        csrf_token=grant.csrf,
        service_account_login_enabled=True,
    )


@router.delete("/session", status_code=204)
async def end_session(request: Request, browser: MemberWrite) -> Response:
    """Revoke the current browser session and expire its cookies."""
    app = portal(request)
    async with app.database.transaction() as store:
        await store.revoke_session(browser.session.handle_digest)
        await store.audit(browser.principal.id, "portal.logout")
    response = Response(status_code=204)
    delete_cookie(response, app.settings, "session")
    delete_cookie(response, app.settings, "csrf")
    return response


@router.get("/mcp-tokens")
async def list_tokens(request: Request, browser: Member) -> TokenList:
    """Return the member's MCP tokens and OpenCode configuration templates."""
    app = portal(request)
    async with app.database.transaction() as store:
        records = await store.list_mcp_tokens(browser.principal.id)
    url = app.settings.portal_mcp_url
    return TokenList(
        items=[TokenView.model_validate(record) for record in records],
        mcp_url=url,
        opencode_v1=opencode_config(url, v2=False),
        opencode_v2=opencode_config(url, v2=True),
    )


@router.post("/mcp-tokens", status_code=201)
async def create_token(request: Request, browser: MemberWrite, body: IssueToken) -> IssuedToken:
    """Issue an MCP token and return its plaintext value once."""
    expires = datetime.now(UTC) + MAX_MCP_TOKEN_LIFETIME
    async with portal(request).database.transaction() as store:
        record, plaintext = await store.issue_mcp_token(browser.principal.id, body.label, expires)
        await store.audit(browser.principal.id, "mcp_token.issue")
    return IssuedToken(record=TokenView.model_validate(record), token=plaintext)


@router.delete("/mcp-tokens/{token_id}", status_code=204)
async def revoke_token(request: Request, browser: MemberWrite, token_id: UUID) -> Response:
    """Revoke one MCP token owned by the current member."""
    async with portal(request).database.transaction() as store:
        if await store.revoke_mcp_token(browser.principal.id, token_id):
            await store.audit(browser.principal.id, "mcp_token.revoke")
    return Response(status_code=204)
