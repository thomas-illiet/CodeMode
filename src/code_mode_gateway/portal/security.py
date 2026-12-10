"""Provide browser-session, cookie, origin, and response-header security."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hmac import compare_digest
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from uuid import UUID

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from code_mode_gateway.portal.settings import PortalSettings

if TYPE_CHECKING:
    from code_mode_gateway.persistence import Store

SESSION_SECONDS = 8 * 60 * 60
LOGIN_SECONDS = 10 * 60
_CSP = (
    b"default-src 'self'; frame-ancestors 'none'; "
    b"base-uri 'none'; object-src 'none'; form-action 'self'"
)


def random_handle() -> str:
    """Generate a cryptographically secure URL-safe handle."""
    return secrets.token_urlsafe(32)


def digest(value: str) -> bytes:
    """Return the SHA-256 digest used to persist a secret handle safely."""
    return hashlib.sha256(value.encode()).digest()


def matches(value: str, expected_digest: bytes) -> bool:
    """Compare a secret value with its stored digest in constant time."""
    return compare_digest(digest(value), expected_digest)


def cookie_name(settings: PortalSettings, kind: str) -> str:
    """Build the deployment-appropriate name for a portal cookie."""
    prefix = "__Host-" if settings.secure_cookies else ""
    return f"{prefix}codemode_{kind}"


def set_cookie(
    response: Response,
    settings: PortalSettings,
    kind: str,
    value: str,
    max_age: int,
) -> None:
    """Set a protected portal cookie with the requested lifetime."""
    response.set_cookie(
        cookie_name(settings, kind),
        value,
        max_age=max_age,
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )


def delete_cookie(response: Response, settings: PortalSettings, kind: str) -> None:
    """Expire a protected portal cookie using its original attributes."""
    response.delete_cookie(
        cookie_name(settings, kind),
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
    )


@dataclass(frozen=True)
class BrowserSessionGrant:
    """Contain the secrets and expiry for a new browser session."""

    handle: str
    csrf: str
    expires_at: datetime


def new_browser_session() -> BrowserSessionGrant:
    """Create fresh browser-session and CSRF credentials."""
    return BrowserSessionGrant(
        handle=random_handle(),
        csrf=random_handle(),
        expires_at=datetime.now(UTC) + timedelta(seconds=SESSION_SECONDS),
    )


async def persist_browser_session(
    store: "Store",
    request: Request,
    settings: PortalSettings,
    principal_id: UUID,
    grant: BrowserSessionGrant,
) -> None:
    """Replace any prior session and persist a new browser-session grant."""
    previous = request.cookies.get(cookie_name(settings, "session"))
    if previous:
        await store.revoke_session(digest(previous))
    await store.create_session(
        principal_id,
        digest(grant.handle),
        digest(grant.csrf),
        grant.expires_at,
    )
    await store.audit(principal_id, "portal.login")


def set_browser_session(
    response: Response, settings: PortalSettings, grant: BrowserSessionGrant
) -> None:
    """Attach session and CSRF cookies for a browser-session grant."""
    set_cookie(response, settings, "session", grant.handle, SESSION_SECONDS)
    set_cookie(response, settings, "csrf", grant.csrf, SESSION_SECONDS)


def require_same_origin(request: Request, settings: PortalSettings) -> None:
    """Reject a state-changing request that did not originate from the portal."""
    origin = request.headers.get("origin")
    if origin is None and (referer := request.headers.get("referer")):
        url = urlsplit(referer)
        origin = f"{url.scheme}://{url.netloc}"
    if origin != settings.origin:
        raise HTTPException(403, "Request origin was rejected.")


class SecurityHeaders:
    """Add non-cacheable browser security headers to portal responses."""

    def __init__(self, app: ASGIApp, *, secure: bool) -> None:
        """Initialize the middleware around an ASGI application."""
        self.app = app
        self.secure = secure

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Forward a request while decorating its HTTP response headers."""

        async def send_headers(message: Message) -> None:
            """Add security headers before forwarding an ASGI response message."""
            if scope["type"] == "http" and message["type"] == "http.response.start":
                path = scope["path"]
                callback = path == "/auth/callback"
                # no-referrer serializes Origin as null on native form POSTs.
                referrer_policy = b"no-referrer" if callback else b"same-origin"
                headers = list(message.get("headers", []))
                if not any(
                    key == b"cache-control" and value == b"no-store" for key, value in headers
                ):
                    headers.append((b"cache-control", b"no-store"))
                headers.extend(
                    (
                        (b"referrer-policy", referrer_policy),
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"content-security-policy", _CSP),
                    )
                )
                if self.secure:
                    headers.append((b"strict-transport-security", b"max-age=31536000"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_headers)
