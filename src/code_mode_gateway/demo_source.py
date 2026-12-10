"""A demo backend that forwards only its authenticated identity over mTLS."""

import base64
import binascii
import secrets
import ssl
from pathlib import Path

import uvicorn
from httpx2 import AsyncClient, HTTPError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

HEADER = "X-CodeMode-Subject"
DEMO_IDENTITIES = {
    "alice": "87926e43-54e6-41f5-8403-011fe94dfcc1",
    "bob": "87926e43-54e6-41f5-8403-011fe94dfcc2",
    "admin": "87926e43-54e6-41f5-8403-011fe94dfcc3",
}


def _identity(authorization: str) -> str | None:
    """Resolve valid demo Basic credentials to a trusted subject identifier."""
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        user, _, password = base64.b64decode(value, validate=True).decode("ascii").partition(":")
    except (binascii.Error, ValueError):
        return None
    if user in DEMO_IDENTITIES and secrets.compare_digest(password, f"demo-{user}"):
        return DEMO_IDENTITIES[user]
    return None


def build_app(tls: ssl.SSLContext) -> Starlette:
    """Build the identity-forwarding demo proxy with a fixed mTLS target."""

    async def proxy(request: Request) -> Response:
        """Authenticate a demo user and proxy only allowlisted MCP headers."""
        identity = _identity(request.headers.get("authorization", ""))
        if identity is None:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="demo"'})
        # Allowlist the protocol headers. An incoming user assertion or Bearer is never forwarded.
        headers = {
            key: value
            for key, value in request.headers.items()
            if key in {"accept", "content-type", "mcp-protocol-version", "mcp-session-id"}
        }
        headers[HEADER] = identity
        try:
            async with AsyncClient(verify=tls, timeout=70, trust_env=False) as client:
                result = await client.request(
                    request.method,
                    "https://mcp-trusted:8443/mcp",
                    headers=headers,
                    content=await request.body(),
                )
        except HTTPError:
            return Response(status_code=502)
        downstream = {
            key: value
            for key, value in result.headers.items()
            if key in {"content-type", "mcp-session-id", "mcp-protocol-version"}
        }
        return Response(result.content, status_code=result.status_code, headers=downstream)

    return Starlette(routes=[Route("/mcp", proxy, methods=["POST"])])


def main() -> None:
    """Load demo client certificates and serve the identity proxy."""
    directory = Path("/demo-client-tls")
    tls = ssl.create_default_context(cafile=str(directory / "server-ca.pem"))
    tls.load_cert_chain(directory / "client.pem", directory / "client.key")
    uvicorn.run(build_app(tls), host="0.0.0.0", port=8080, access_log=False)  # noqa: S104


if __name__ == "__main__":
    main()
