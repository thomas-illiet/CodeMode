from uuid import uuid4

import pytest
from pydantic import ValidationError

from code_mode_gateway.catalog.config import Manifest, Upstream
from code_mode_gateway.catalog.endpoints import endpoint_origin


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://Example.test/mcp", ("https", "example.test", 443)),
        ("http://internal.test:8080/path", ("http", "internal.test", 8080)),
        ("HTTP://INTERNAL.test:8080/mcp", ("http", "internal.test", 8080)),
        ("https://[2001:db8::1]:8443/mcp", ("https", "2001:db8::1", 8443)),
        ("http://internal.test", ("http", "internal.test", 80)),
    ],
)
def test_endpoint_origin_includes_the_scheme_host_and_port(url, origin):
    assert endpoint_origin(url) == origin


@pytest.mark.parametrize(
    "endpoint",
    [
        "not an endpoint",
        "https://example.test/mcp?token=private",
        "https://example.test/mcp#fragment",
        "https://example.test/p ath",
        "https://example.test\n/mcp",
        "https://username:secret@example.test/mcp",
        "https://example.test:0/mcp",
        "https://example.test:65536/mcp",
        "https://example.test\\mcp",
        "file:///mcp",
    ],
)
def test_dynamic_endpoint_validation_rejects_non_mcp_urls(endpoint):
    with pytest.raises(ValueError, match=r"HTTP|Port"):
        endpoint_origin(endpoint)


def test_manifest_can_approve_custom_origins_with_an_empty_initial_catalog():
    manifest = Manifest(version=1, upstreams=(), custom_endpoint_origins=("https://example.test",))
    assert manifest.upstreams == ()
    assert endpoint_origin(manifest.custom_endpoint_origins[0], origin_only=True) == (
        "https",
        "example.test",
        443,
    )


@pytest.mark.parametrize(
    "origins",
    [(), ("https://example.test/mcp",), ("https://example.test", "https://EXAMPLE.test:443/")],
)
def test_manifest_rejects_empty_approval_invalid_origins_and_duplicate_origins(origins):
    with pytest.raises(ValidationError):
        Manifest(version=1, upstreams=(), custom_endpoint_origins=origins)


def test_manifest_cannot_define_private_mcps_or_duplicate_oauth_origins():
    settings = {
        "id": "example",
        "url": "https://example.test/mcp",
        "namespace": "example",
        "owner_id": uuid4(),
        "allowed_tools": [{"name": "read"}],
    }
    with pytest.raises(ValidationError, match="only use personal credentials"):
        Upstream.model_validate(settings)
    private = Upstream.model_validate({**settings, "required": False})
    with pytest.raises(ValidationError, match="Configure private MCPs in the portal"):
        Manifest(version=1, upstreams=(private,))
    with pytest.raises(ValidationError, match="OAuth token origins must be distinct"):
        Manifest(
            version=1,
            upstreams=(),
            custom_endpoint_origins=("https://example.test",),
            oauth_token_origins=("https://login.test", "https://LOGIN.test:443/"),
        )
