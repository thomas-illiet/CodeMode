"""Validate connector endpoints and reduce them to canonical origins."""

import re
from urllib.parse import urlsplit

type EndpointOrigin = tuple[str, str, int]

MAX_ENDPOINT_LENGTH = 2048
_AUTHORITY = re.compile(r"(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:.]+\])(?::[0-9]{1,5})?")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_INVALID_ENDPOINT = "Use an HTTP(S) URL without credentials, a query, or a fragment."


def endpoint_origin(endpoint: str, *, origin_only: bool = False) -> EndpointOrigin:
    """Validate an HTTP endpoint and return its scheme, host, and effective port."""
    if (
        not 1 <= len(endpoint) <= MAX_ENDPOINT_LENGTH
        or not endpoint.isascii()
        or not endpoint.isprintable()
        or any(character in endpoint for character in " \\?#")
    ):
        raise ValueError(_INVALID_ENDPOINT)

    url = urlsplit(endpoint)
    default_port = _DEFAULT_PORTS.get(url.scheme)
    if default_port is None or url.hostname is None or not _AUTHORITY.fullmatch(url.netloc):
        raise ValueError(_INVALID_ENDPOINT)
    port = url.port
    if port == 0:
        raise ValueError(_INVALID_ENDPOINT)
    if origin_only and url.path not in {"", "/"}:
        raise ValueError("Approve an HTTP(S) origin without an endpoint path.")

    return url.scheme, url.hostname, port or default_port
