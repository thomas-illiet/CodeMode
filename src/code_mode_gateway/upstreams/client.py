"""Build isolated, authenticated FastMCP clients for approved upstreams."""

import ssl
from functools import partial
from urllib.parse import urlsplit

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from httpx2 import AsyncClient, Auth, Timeout, create_ssl_context
from pydantic import SecretStr

from code_mode_gateway.catalog.config import Upstream, UpstreamTLS
from code_mode_gateway.upstreams.managed_auth import PreparedCredentials, reject_encrypted_key


def resolve_upstream_token(source: Upstream) -> Upstream:
    """Load a configured token file into an immutable upstream copy."""
    auth = source.auth
    if auth is None or auth.token_file is None:
        return source
    try:
        token = auth.token_file.read_text(encoding="utf-8").strip()
        auth.render(token)
    except (OSError, ValueError):
        raise ValueError("The configured upstream token could not be loaded.") from None
    return source.model_copy(
        update={"auth": auth.model_copy(update={"token": SecretStr(token), "token_file": None})}
    )


def _client_trust_context(tls: UpstreamTLS) -> ssl.SSLContext:
    """Build an isolated server-verification context for upstream TLS."""
    files = (tls.client_cert_file, tls.client_key_file, tls.ca_file)
    if any(path is not None and not path.is_file() for path in files):
        raise ValueError("Upstream TLS files must be regular files.")
    if tls.ca_file is None:
        return create_ssl_context(trust_env=False)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=tls.ca_file)
    if not context.cert_store_stats()["x509_ca"]:
        raise ValueError("The upstream CA file must contain a CA certificate.")
    return context


def _verified_client_context(tls: UpstreamTLS) -> ssl.SSLContext:
    """Load client credentials into a verified upstream TLS context."""
    try:
        context = _client_trust_context(tls)
        # A supplied callback prevents OpenSSL from prompting for an encrypted key.
        context.load_cert_chain(
            tls.client_cert_file, tls.client_key_file, password=reject_encrypted_key
        )
    except (OSError, ValueError):
        raise ValueError(
            "The upstream TLS credentials or trust bundle could not be loaded."
        ) from None
    return context


def _isolated_http_client(
    headers: dict[str, str] | None = None,
    timeout: Timeout | None = None,
    auth: Auth | None = None,
    *,
    tls: UpstreamTLS | None = None,
    tls_context: ssl.SSLContext | None = None,
    **_options: object,
) -> AsyncClient:
    """Create an HTTP client without ambient trust, redirects, or proxy state."""
    # Transport defaults normally allow redirects. Keep the configured origin fixed.
    verify = tls_context or (_verified_client_context(tls) if tls is not None else True)
    return AsyncClient(
        headers=headers,
        timeout=timeout or Timeout(30, read=300),
        auth=auth,
        verify=verify,
        follow_redirects=False,
        trust_env=False,
    )


def _outbound_auth_headers(source: Upstream, token: str | None) -> dict[str, str]:
    """Build the configured outbound authentication header for a source."""
    if source.auth is None:
        if token is not None:
            raise ValueError("This upstream does not accept a personal token.")
        return {}
    if source.auth.token is not None:
        if token is not None:
            raise ValueError("This upstream uses its configured token.")
        token = source.auth.token.get_secret_value()
    if token is None:
        raise ValueError("This upstream requires a personal token.")
    return {source.auth.header: source.auth.render(token)}


def _managed_headers(source: Upstream, prepared: PreparedCredentials) -> dict[str, str]:
    """Build headers or validate TLS for prepared managed credentials."""
    policy = source.web_auth
    if policy is not None and policy.method == "mtls":
        context = prepared.tls_context
        if (
            context is None
            or prepared.token is not None
            or context.verify_mode != ssl.CERT_REQUIRED
            or not context.check_hostname
            or urlsplit(source.remote_url).scheme != "https"
        ):
            raise ValueError("This upstream requires verified client TLS credentials.")
        return {}
    if prepared.token is None or prepared.tls_context is not None:
        raise ValueError("This upstream requires a managed bearer token.")
    return {"Authorization": f"Bearer {prepared.token}"}


def connect(
    source: Upstream,
    *,
    token: str | None = None,
    prepared: PreparedCredentials | None = None,
) -> Client[StreamableHttpTransport]:
    """Build a fixed-origin MCP client with the source's approved credentials."""
    source = resolve_upstream_token(source)
    if source.web_auth is not None:
        if prepared is None or token is not None:
            raise ValueError("This upstream requires managed credentials.")
        headers = _managed_headers(source, prepared)
    else:
        if prepared is not None:
            raise ValueError("This upstream does not accept managed credentials.")
        headers = _outbound_auth_headers(source, token)

    tls_context = prepared.tls_context if prepared is not None else None

    transport = StreamableHttpTransport(
        source.remote_url,
        headers=headers,
        httpx_client_factory=partial(
            _isolated_http_client, tls=source.tls, tls_context=tls_context
        ),
    )
    return Client(
        transport,
        timeout=source.timeout_seconds,
        init_timeout=source.timeout_seconds,
        log_handler=None,
    )
