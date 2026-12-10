import pytest
from pydantic import ValidationError

from code_mode_gateway.catalog.config import Manifest, Upstream
from code_mode_gateway.catalog.web_auth import (
    CredentialInput,
    CredentialInputError,
    WebAuthPolicy,
    credential_payload,
)


@pytest.mark.parametrize(
    "endpoint",
    [
        {},
        {"token_url": "https://idp.invalid/token", "discovery_url": "https://idp.invalid/metadata"},
        {"token_url": "https://user:secret@idp.invalid/token"},
        {"discovery_url": "https://idp.invalid"},
        {"token_url": "https://idp.invalid/token", "oauth_scope": 'bad"scope'},
    ],
)
def test_oauth_policy_rejects_malformed_url_or_scopes(endpoint):
    with pytest.raises(ValidationError):
        WebAuthPolicy(method="oauth", scope="personal", **endpoint)


def test_policy_accepts_well_known_and_rejects_oauth_fields_for_other_methods():
    policy = WebAuthPolicy(
        method="oauth",
        scope="shared",
        discovery_url="https://idp.invalid/realms/tools/.well-known/openid-configuration",
        oauth_scope="read tools:read",
    )
    assert policy.discovery_url is not None
    assert policy.oauth_scope == "read tools:read"
    direct_url = "https://idp.invalid/token"
    with pytest.raises(ValidationError, match="OAuth settings require"):
        WebAuthPolicy(method="bearer", scope="personal", token_url=direct_url)


@pytest.mark.parametrize(
    ("method", "values"),
    [
        ("bearer", {"token": "sentinel fixture"}),
        ("bearer", {"token": "sentinel\nfixture"}),
        ("bearer", {"token": "sentinel", "client_id": "unexpected"}),
        ("oauth", {"client_secret": "sentinel"}),
        ("mtls", {"certificate": "sentinel", "private_key": "\0"}),
    ],
)
def test_credentials_require_only_the_selected_material(method, values):
    endpoint = {"token_url": "https://idp.invalid/token"} if method == "oauth" else {}
    policy = WebAuthPolicy(method=method, scope="personal", **endpoint)
    material = CredentialInput(**values)
    assert "sentinel" not in repr(material)
    with pytest.raises(CredentialInputError) as rejected:
        credential_payload(policy, material)
    assert "sentinel" not in str(rejected.value)


def test_pem_input_and_size_limit():
    policy = WebAuthPolicy(method="mtls", scope="personal")
    values = {"certificate": "fixture chain", "private_key": "fixture key", "ca_certificate": "ca"}
    assert credential_payload(policy, CredentialInput(**values)) == values
    with pytest.raises(ValidationError, match="at most"):
        CredentialInput(private_key="x" * (16384 + 1))


def test_managed_auth_does_not_override_a_deployment_profile():
    policy = WebAuthPolicy(method="mtls", scope="shared")
    fields = {
        "id": "inventory",
        "namespace": "inventory",
        "allowed_tools": [{"name": "read"}],
    }
    source = Upstream(url="https://mcp.invalid", web_auth=policy, **fields)
    assert source.credential_mode == "mtls"
    with pytest.raises(ValidationError, match="MCP catalog"):
        Manifest(version=1, upstreams=(source,))
    with pytest.raises(ValidationError, match="HTTPS"):
        Upstream(url="http://mcp.invalid", web_auth=policy, **fields)
    with pytest.raises(ValidationError, match="custom MCP endpoint"):
        Upstream(
            url="https://mcp.invalid",
            web_auth=policy,
            auth={"header": "Authorization", "value": "Bearer {token}"},
            **fields,
        )
