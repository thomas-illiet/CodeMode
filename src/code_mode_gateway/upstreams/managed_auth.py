"""Prepare bounded, policy-approved credentials for upstream MCP services."""

from __future__ import annotations

import asyncio
import json
import os
import ssl
from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import TYPE_CHECKING, Any
from urllib.parse import quote_plus

from httpx2 import AsyncClient, BasicAuth, HTTPError, create_ssl_context

from code_mode_gateway.catalog.endpoints import EndpointOrigin, endpoint_origin

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from code_mode_gateway.catalog.web_auth import WebAuthPolicy


_DISCOVERY_SUFFIX = "/.well-known/openid-configuration"
_MAX_RESPONSE_BYTES = 64 * 1024
_MAX_TOKEN_LENGTH = 8192
_REQUEST_DEADLINE_SECONDS = 10
_CACHE_SIZE = 128
_CACHE_TTL_SECONDS = 600
_TOKEN_EXPIRY_MARGIN_SECONDS = 10
_CACHE_LOCK_STRIPES = 16


class ManagedAuthError(ValueError):
    """An upstream credential could not be prepared safely."""


@dataclass(frozen=True)
class PreparedCredentials:
    """Hold a validated bearer token or TLS context for one upstream request."""

    token: str | None = field(default=None, repr=False)
    tls_context: ssl.SSLContext | None = field(default=None, repr=False)


@dataclass(frozen=True)
class _CachedToken:
    credentials: PreparedCredentials
    expires_at: float


def _read_bearer(value: object) -> str:
    """Validate and return a bounded printable ASCII bearer token."""
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= _MAX_TOKEN_LENGTH
        or not value.isascii()
        or not value.isprintable()
        or " " in value
    ):
        raise ManagedAuthError("The upstream bearer token is invalid.")
    return value


def reject_encrypted_key() -> str:
    """Reject password-protected private keys during TLS context loading."""
    raise ManagedAuthError("Encrypted private keys are unsupported for upstream TLS.")


def _write_private_file(path: Path, value: str) -> None:
    """Write credential material to a newly created owner-only file."""
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        stream.write(value)


def _tls_context(payload: Mapping[str, str]) -> ssl.SSLContext:
    """Build a client TLS context from certificate and private-key material."""
    try:
        ca_certificate = payload.get("ca_certificate")
        if ca_certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_verify_locations(cadata=ca_certificate)
            if not context.cert_store_stats()["x509_ca"]:
                raise ManagedAuthError("The upstream CA bundle must contain a CA certificate.")
        else:
            context = create_ssl_context(trust_env=False)

        with TemporaryDirectory(prefix="codemode-upstream-") as temporary:
            certificate = Path(temporary) / "client.pem"
            private_key = Path(temporary) / "client.key"
            _write_private_file(certificate, payload["certificate"])
            _write_private_file(private_key, payload["private_key"])
            context.load_cert_chain(certificate, private_key, password=reject_encrypted_key)
    except (OSError, ValueError, KeyError):
        raise ManagedAuthError(
            "The upstream TLS credentials or trust bundle are invalid."
        ) from None
    return context


async def _read_json(
    client: AsyncClient,
    method: str,
    url: str,
    *,
    data: dict[str, str] | None = None,
    auth: BasicAuth | None = None,
) -> dict[str, Any]:
    """Request a bounded, identity-encoded JSON object from an identity provider."""
    async with client.stream(method, url, data=data, auth=auth) as response:
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity").casefold() != "identity":
            raise ManagedAuthError(
                "The upstream identity provider returned an unsupported encoding."
            )
        body = bytearray()
        async for part in response.aiter_raw():
            if len(body) + len(part) > _MAX_RESPONSE_BYTES:
                raise ManagedAuthError("The upstream identity provider response is too large.")
            body.extend(part)
    result = json.loads(body)
    if not isinstance(result, dict):
        raise ManagedAuthError("The upstream identity provider response is invalid.")
    return result


class ManagedAuthResolver:
    """Prepare and cache approved bearer, OAuth, or mTLS upstream credentials."""

    def __init__(self, approved_oauth_origins: Collection[str]) -> None:
        """Initialize the resolver with OAuth origins permitted by the manifest."""
        self._approved_origins = frozenset(
            endpoint_origin(origin, origin_only=True) for origin in approved_oauth_origins
        )
        self._cache: OrderedDict[str, _CachedToken] = OrderedDict()
        self._locks = tuple(asyncio.Lock() for _ in range(_CACHE_LOCK_STRIPES))

    async def prepare(
        self, policy: WebAuthPolicy, payload: Mapping[str, str]
    ) -> PreparedCredentials:
        """Prepare credentials according to a connector's managed-auth policy."""
        if policy.method == "bearer":
            return PreparedCredentials(token=_read_bearer(payload.get("token")))
        if policy.method == "mtls":
            return PreparedCredentials(tls_context=_tls_context(payload))
        return await self._oauth(policy, payload)

    def _approve(self, url: str) -> EndpointOrigin:
        """Validate an OAuth URL and return its approved origin."""
        try:
            origin = endpoint_origin(url)
        except ValueError:
            raise ManagedAuthError("The upstream OAuth endpoint URL is invalid.") from None
        if origin not in self._approved_origins:
            raise ManagedAuthError("The upstream OAuth endpoint origin is not approved.")
        return origin

    async def _discover(self, client: AsyncClient, url: str, origin: EndpointOrigin) -> str:
        """Resolve and validate a token endpoint from OIDC discovery metadata."""
        if not url.endswith(_DISCOVERY_SUFFIX):
            raise ManagedAuthError("The upstream OIDC discovery URL is invalid.")
        metadata = await _read_json(client, "GET", url)
        issuer = url.removesuffix(_DISCOVERY_SUFFIX)
        endpoint = metadata.get("token_endpoint")
        if (
            metadata.get("issuer") not in (issuer, f"{issuer}/")
            or not isinstance(endpoint, str)
            or self._approve(endpoint) != origin
        ):
            raise ManagedAuthError("The upstream OIDC issuer or token endpoint does not match.")
        return endpoint

    async def _request_token(
        self, policy: WebAuthPolicy, client_id: str, client_secret: str
    ) -> tuple[PreparedCredentials, int]:
        """Request an OAuth token and return its safe cache lifetime."""
        endpoint = policy.discovery_url or policy.token_url
        if not endpoint:
            raise ManagedAuthError("The upstream OAuth token endpoint is missing.")
        origin = self._approve(endpoint)
        form = {"grant_type": "client_credentials"}
        if policy.oauth_scope:
            form["scope"] = policy.oauth_scope
        auth = BasicAuth(quote_plus(client_id, safe=""), quote_plus(client_secret, safe=""))
        try:
            async with (
                asyncio.timeout(_REQUEST_DEADLINE_SECONDS),
                AsyncClient(
                    timeout=_REQUEST_DEADLINE_SECONDS,
                    follow_redirects=False,
                    trust_env=False,
                    headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                ) as client,
            ):
                if policy.discovery_url:
                    endpoint = await self._discover(client, endpoint, origin)
                data = await _read_json(client, "POST", endpoint, data=form, auth=auth)
        except ManagedAuthError:
            raise
        except (HTTPError, TimeoutError, ValueError, RecursionError):
            raise ManagedAuthError(
                "The upstream OAuth token request could not be completed."
            ) from None

        token_type = data.get("token_type")
        if not isinstance(token_type, str) or token_type.casefold() != "bearer":
            raise ManagedAuthError("The upstream OAuth response did not contain a bearer token.")
        expires_in = data.get("expires_in")
        if type(expires_in) is int:
            ttl = min(_CACHE_TTL_SECONDS, expires_in - _TOKEN_EXPIRY_MARGIN_SECONDS)
        else:
            ttl = 0
        return PreparedCredentials(token=_read_bearer(data.get("access_token"))), ttl

    async def _oauth(
        self, policy: WebAuthPolicy, payload: Mapping[str, str]
    ) -> PreparedCredentials:
        """Return cached or freshly requested OAuth client credentials."""
        client_id, client_secret = payload.get("client_id"), payload.get("client_secret")
        if not client_id or not client_secret:
            raise ManagedAuthError("The upstream OAuth client credentials are missing.")
        key = sha256(
            json.dumps(
                (
                    policy.scope,
                    policy.token_url,
                    policy.discovery_url,
                    policy.oauth_scope,
                    client_id,
                    client_secret,
                )
            ).encode()
        ).hexdigest()
        lock = self._locks[int(key[:8], 16) % len(self._locks)]
        async with lock:
            now = monotonic()
            cached = self._cache.get(key)
            if cached is not None and now < cached.expires_at:
                self._cache.move_to_end(key)
                return cached.credentials
            self._cache.pop(key, None)
            credentials, ttl = await self._request_token(policy, client_id, client_secret)
            if ttl > 0:
                self._cache[key] = _CachedToken(credentials, now + ttl)
                self._cache.move_to_end(key)
                if len(self._cache) > _CACHE_SIZE:
                    self._cache.popitem(last=False)
            return credentials
