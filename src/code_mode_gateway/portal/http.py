"""Expose request-scoped portal services and authenticated browser identity."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from starlette.exceptions import HTTPException
from starlette.requests import Request

from code_mode_gateway.catalog.endpoints import endpoint_origin
from code_mode_gateway.catalog.published import CatalogEndpointError, CatalogEndpointIssue
from code_mode_gateway.persistence import BrowserSession, Database, Principal
from code_mode_gateway.portal.oidc import OIDCClient
from code_mode_gateway.portal.security import cookie_name, digest, matches
from code_mode_gateway.portal.settings import PortalSettings

if TYPE_CHECKING:
    from code_mode_gateway.upstreams.personal import ConnectorService


@dataclass(frozen=True)
class Portal:
    """Group the services required by portal request handlers."""

    settings: PortalSettings
    database: Database
    oidc: OIDCClient
    connectors: "ConnectorService"

    def reject_portal_endpoint(self, endpoint: str | None) -> None:
        """Reject a connector endpoint that targets the portal itself."""
        if endpoint is None:
            return
        try:
            _, hostname, port = endpoint_origin(endpoint.strip(), origin_only=True)
            _, portal_hostname, portal_port = endpoint_origin(
                self.settings.origin, origin_only=True
            )
        except ValueError:
            return
        if (hostname, port) == (portal_hostname, portal_port):
            raise CatalogEndpointError(CatalogEndpointIssue.PORTAL)


@dataclass(frozen=True)
class Browser:
    """Represent an authenticated browser session and its CSRF value."""

    principal: Principal
    session: BrowserSession
    csrf: str


def portal(request: Request) -> Portal:
    """Return the portal service container attached to a request app."""
    return request.app.state.portal


async def identify(request: Request) -> Browser | None:
    """Resolve a valid browser session from the signed cookies on a request."""
    app = portal(request)
    handle = request.cookies.get(cookie_name(app.settings, "session"))
    csrf = request.cookies.get(cookie_name(app.settings, "csrf"))
    if not handle or not csrf:
        return None
    async with app.database.transaction() as store:
        session = await store.get_session(digest(handle))
        if session is None or not matches(csrf, session.csrf_digest):
            return None
        principal = await store.get_principal(session.principal_id)
        if principal is None or principal.suspended_at is not None:
            return None
    return Browser(principal, session, csrf)


async def require_browser(request: Request, *, admin: bool = False) -> Browser:
    """Require an authenticated browser and optionally an administrator role."""
    browser = await identify(request)
    if browser is None:
        raise HTTPException(401, "Sign in to access this page.")
    if admin and not browser.principal.is_admin:
        raise HTTPException(403, "This page is for administrators.")
    return browser
