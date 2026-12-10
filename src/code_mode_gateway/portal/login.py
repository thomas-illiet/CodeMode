"""Implement the browser-facing OpenID Connect authorization flow."""

from datetime import UTC, datetime, timedelta

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Route

from code_mode_gateway.portal.http import portal
from code_mode_gateway.portal.oidc import OIDCError
from code_mode_gateway.portal.security import (
    LOGIN_SECONDS,
    cookie_name,
    delete_cookie,
    digest,
    new_browser_session,
    persist_browser_session,
    random_handle,
    set_browser_session,
    set_cookie,
)

_LOGIN_PURPOSE = "oidc-login"


async def start(request: Request) -> Response:
    """Start an OIDC authorization-code flow bound to secure cookies."""
    app = portal(request)
    binding, state, verifier, nonce = (random_handle() for _ in range(4))
    try:
        url = await app.oidc.authorization_url(state=state, verifier=verifier, nonce=nonce)
    except OIDCError:
        raise HTTPException(503, "The sign-in service is temporarily unavailable.") from None
    async with app.database.transaction() as store:
        await store.add_oauth_attempt(
            digest(state),
            digest(binding),
            _LOGIN_PURPOSE,
            verifier,
            digest(nonce),
            datetime.now(UTC) + timedelta(seconds=LOGIN_SECONDS),
        )
    response = RedirectResponse(url, status_code=303)
    set_cookie(response, app.settings, "login", binding, LOGIN_SECONDS)
    return response


async def callback(request: Request) -> Response:
    """Consume an OIDC callback and create an authenticated browser session."""
    app = portal(request)
    settings = app.settings
    binding = request.cookies.get(cookie_name(settings, "login"))
    state = request.query_params.get("state")
    code = request.query_params.get("code")
    if not binding or not state or not code or request.query_params.get("error"):
        raise HTTPException(400, "Sign-in is incomplete. Sign in again.")
    async with app.database.transaction() as store:
        attempt = await store.consume_oauth_attempt(digest(state), digest(binding), _LOGIN_PURPOSE)
    if attempt is None or attempt.nonce_digest is None:
        raise HTTPException(400, "The sign-in request has expired or has already been used.")
    try:
        identity = await app.oidc.exchange(
            code=code, verifier=attempt.verifier, nonce_digest=attempt.nonce_digest
        )
    except OIDCError:
        raise HTTPException(400, "Sign-in failed. Try again.") from None
    grant = new_browser_session()
    async with app.database.transaction() as store:
        principal = await store.upsert_principal(
            identity.issuer,
            identity.subject,
            display_name=identity.display_name,
            email=identity.email,
        )
        if principal.suspended_at is not None:
            raise HTTPException(403, "This account is suspended.")
        await persist_browser_session(store, request, settings, principal.id, grant)
    response = RedirectResponse("/connexions", status_code=303)
    set_browser_session(response, settings, grant)
    delete_cookie(response, settings, "login")
    return response


routes = [
    Route("/auth/login", start),
    Route("/auth/callback", callback),
]
