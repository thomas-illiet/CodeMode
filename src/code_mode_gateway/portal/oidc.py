"""Discover an OIDC provider and validate authorization-code identities."""

import base64
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx2
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

from code_mode_gateway.portal.security import digest, matches
from code_mode_gateway.portal.settings import PortalSettings

_SIGNATURE_ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "ES256", "ES384", "EdDSA")
_CLOCK_SKEW = 60
_MAX_IDENTITY_LENGTH = 255


class OIDCError(ValueError):
    """The identity provider could not complete authentication."""


@dataclass(frozen=True)
class Identity:
    """Represent the validated identity claims accepted by the portal."""

    issuer: str
    subject: str
    display_name: str | None
    email: str | None


@dataclass(frozen=True)
class Endpoints:
    """Group the authorization, token, and signing-key endpoints."""

    authorization: str
    token: str
    jwks: str


class OIDCClient:
    """Perform OIDC discovery, authorization, exchange, and claim validation."""

    def __init__(
        self, settings: PortalSettings, http: httpx2.AsyncClient, client_secret: str
    ) -> None:
        """Initialize the client with validated settings and an HTTP transport."""
        self.settings = settings
        self.http = http
        self.client_secret = client_secret

    async def _endpoints(self) -> Endpoints:
        """Resolve configured or discovered OIDC provider endpoints."""
        settings = self.settings
        if settings.oidc_authorization_url and settings.oidc_token_url and settings.oidc_jwks_url:
            return Endpoints(
                settings.oidc_authorization_url, settings.oidc_token_url, settings.oidc_jwks_url
            )
        discovery = settings.oidc_discovery_url or (
            f"{settings.oidc_issuer.rstrip('/')}/.well-known/openid-configuration"
        )
        try:
            response = await self.http.get(discovery)
            response.raise_for_status()
            metadata = response.json()
            if metadata["issuer"] != settings.oidc_issuer:
                raise OIDCError("unexpected issuer in OIDC discovery")
            endpoints = Endpoints(
                settings.oidc_authorization_url or metadata["authorization_endpoint"],
                settings.oidc_token_url or metadata["token_endpoint"],
                settings.oidc_jwks_url or metadata["jwks_uri"],
            )
            for endpoint in (endpoints.authorization, endpoints.token, endpoints.jwks):
                settings.validate_endpoint(endpoint)
        except (httpx2.HTTPError, ValueError, TypeError, KeyError) as error:
            raise OIDCError("OIDC discovery failed") from error
        return endpoints

    async def authorization_url(self, *, state: str, verifier: str, nonce: str) -> str:
        """Build a PKCE-protected OIDC authorization URL."""
        endpoints = await self._endpoints()
        challenge = base64.urlsafe_b64encode(digest(verifier)).decode().rstrip("=")
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.oidc_client_id,
                "redirect_uri": self.settings.oidc_redirect_uri,
                "scope": "openid profile email",
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{endpoints.authorization}?{query}"

    async def exchange(self, *, code: str, verifier: str, nonce_digest: bytes) -> Identity:
        """Exchange an authorization code and validate the returned ID token."""
        endpoints = await self._endpoints()
        try:
            token_response = await self.http.post(
                endpoints.token,
                auth=(self.settings.oidc_client_id, self.client_secret),
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.settings.oidc_redirect_uri,
                    "code_verifier": verifier,
                },
            )
            token_response.raise_for_status()
            id_token = token_response.json()["id_token"]
            if not isinstance(id_token, str):
                raise OIDCError("missing ID token")
            jwks_response = await self.http.get(endpoints.jwks)
            jwks_response.raise_for_status()
            keyset = KeySet.import_key_set(jwks_response.json())
            token = jwt.decode(id_token, keyset, algorithms=_SIGNATURE_ALGORITHMS)
            return self._identity(token.claims, nonce_digest)
        except (httpx2.HTTPError, JoseError, ValueError, TypeError, KeyError) as error:
            raise OIDCError("OIDC exchange failed") from error

    def _identity(self, claims: dict[str, Any], nonce_digest: bytes) -> Identity:
        """Validate ID-token claims and extract a bounded portal identity."""
        settings = self.settings
        now = int(time.time())
        issued_at, expires = claims.get("iat"), claims.get("exp")
        if (
            type(issued_at) is not int
            or type(expires) is not int
            or issued_at > now + _CLOCK_SKEW
            or expires <= now - _CLOCK_SKEW
            or expires <= issued_at
        ):
            raise OIDCError("invalid ID token lifetime")
        not_before = claims.get("nbf")
        if not_before is not None and (
            type(not_before) is not int or not_before > now + _CLOCK_SKEW
        ):
            raise OIDCError("ID token is not yet valid")
        audience = claims.get("aud")
        audiences = [audience] if isinstance(audience, str) else audience
        authorized_party = claims.get("azp")
        if (
            not isinstance(audiences, list)
            or not all(isinstance(item, str) for item in audiences)
            or settings.oidc_client_id not in audiences
            or (len(audiences) > 1 and authorized_party is None)
            or (authorized_party is not None and authorized_party != settings.oidc_client_id)
        ):
            raise OIDCError("unexpected ID token audience")
        nonce, subject = claims.get("nonce"), claims.get("sub")
        if (
            claims.get("iss") != settings.oidc_issuer
            or not isinstance(nonce, str)
            or not matches(nonce, nonce_digest)
            or not isinstance(subject, str)
            or not subject
            or len(subject) > _MAX_IDENTITY_LENGTH
        ):
            raise OIDCError("invalid ID token identity")
        name = claims.get("name")
        email = claims.get("email") if claims.get("email_verified") is True else None
        return Identity(
            settings.oidc_issuer,
            subject,
            name[:_MAX_IDENTITY_LENGTH] if isinstance(name, str) else None,
            email[:_MAX_IDENTITY_LENGTH] if isinstance(email, str) else None,
        )
