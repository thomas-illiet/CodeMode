import pytest
from pydantic import ValidationError

from code_mode_gateway.catalog.config import Manifest, OutboundAuth, Upstream, load_manifest
from code_mode_gateway.upstreams.client import connect


@pytest.mark.parametrize(
    "header",
    [
        " Host",
        "X-Key:",
        "X-Key\n",
        "HOST",
        "Transfer-Encoding",
        "MCP-Session-Id",
        "Proxy-Authorization",
        "Content-Length",
        "X-Forwarded-Host",
        "X_Forwarded_Host",
        "X-CodeMode-Subject",
        "x_codemode_subject",
        "X.CodeMode.Subject",
        "X-Envoy-Original-Dst-Host",
        "X-Rewrite-URL",
    ],
)
def test_manifest_rejects_reserved_or_invalid_header_names(header):
    with pytest.raises(ValidationError, match="non-reserved"):
        OutboundAuth(header=header, value="{token}")


@pytest.mark.parametrize(
    "value",
    [
        "Bearer",
        "{token} - {token}",
        "{{token}}",
        "{token!s}",
        "{token}{other}",
        "\t{token}",
        "clé {token}",
        "{token}\r\n",
        " {token}",
    ],
)
def test_manifest_rejects_invalid_header_templates(value):
    with pytest.raises(ValidationError, match="printable ASCII"):
        OutboundAuth(header="X-API-Key", value=value)


@pytest.fixture
def raw_upstream():
    return {
        "id": "inventory",
        "namespace": "inventory",
        "url": "https://fixtures.invalid/mcp",
        "allowed_tools": [{"name": "get_asset"}],
    }


@pytest.mark.parametrize("auth", ["bearer", "oauth", "anonymous", None])
def test_manifest_rejects_non_object_auth_configuration(raw_upstream, auth):
    with pytest.raises(ValidationError):
        Upstream.model_validate(raw_upstream | {"auth": auth})


@pytest.mark.parametrize(
    "vendor",
    [
        pytest.param(
            (
                "atlassian",
                "https://mcp.atlassian.com/v2/mcp",
                "https://mcp.atlassian.com/v2/mcp?tools=all",
                "https://mcp.atlassian.com/v1/mcp",
            ),
            id="atlassian",
        ),
        pytest.param(
            (
                "github",
                "https://api.githubcopilot.com/mcp/readonly",
                "https://api.githubcopilot.com/mcp/readonly",
                "https://api.githubcopilot.com/mcp/",
            ),
            id="github",
        ),
    ],
)
@pytest.mark.parametrize("configured", [False, True])
def test_vendor_transport_constraints_are_independent_of_header(raw_upstream, vendor, configured):
    adapter, endpoint, remote_url, rejected = vendor
    configuration = raw_upstream | {
        "adapter": adapter,
        "url": endpoint,
        "auth": {"header": "X-API-Key", "value": "{token}"},
    }
    sample = "fixture"
    if configured:
        configuration["auth"]["token"] = sample
    source = Upstream.model_validate(configuration)
    outbound = connect(source, token=None if configured else sample).transport
    assert outbound.url == remote_url
    assert outbound.headers == {"X-API-Key": "fixture"}
    with pytest.raises(ValidationError, match="requires"):
        Upstream.model_validate(configuration | {"url": rejected})
    with pytest.raises(ValidationError, match="requires"):
        Upstream.model_validate(
            {key: value for key, value in configuration.items() if key != "auth"}
        )


@pytest.mark.parametrize("token", ["", "key\n2", "key\0", "key\r", "clé", " key"])
def test_rejects_non_printable_or_empty_credentials(raw_upstream, token):
    personal = Upstream.model_validate(
        raw_upstream | {"auth": {"header": "X-API-Key", "value": "{token}"}}
    )
    with pytest.raises(ValueError, match="must contain printable ASCII"):
        connect(personal, token=token)


def test_token_presence_must_match_upstream_configuration(raw_upstream):
    anonymous = Upstream.model_validate(raw_upstream)
    personal = Upstream.model_validate(
        raw_upstream | {"auth": {"header": "Authorization", "value": 'Token "{token}"'}}
    )
    assert not anonymous.is_personal
    assert anonymous.credential_mode == "anonymous"
    assert personal.credential_mode == "personal"
    assert not connect(anonymous).transport.headers
    sample = "fixture"
    assert connect(personal, token=sample).transport.headers == {"Authorization": 'Token "fixture"'}
    with pytest.raises(ValueError, match="does not accept"):
        connect(anonymous, token=sample)
    with pytest.raises(ValueError, match="requires"):
        connect(personal)


def test_configured_secret_is_masked_and_cannot_be_overridden(raw_upstream):
    sample = "fixture-server-value"
    source = Upstream.model_validate(
        raw_upstream | {"auth": {"header": "X-API-Key", "value": "{token}", "token": sample}}
    )
    assert source.credential_mode == "configured"
    assert not source.is_personal
    assert sample not in repr(source)
    assert sample not in source.model_dump_json()
    assert connect(source).transport.headers == {"X-API-Key": sample}
    with pytest.raises(ValueError, match="uses its configured token"):
        connect(source, token=sample)


def test_fixed_token_file_is_read_at_connection_time_and_cannot_be_overridden(
    raw_upstream, tmp_path
):
    token_file = tmp_path / "token"
    auth = {"header": "X-API-Key", "value": "{token}", "token_file": str(token_file)}
    source = Upstream.model_validate(raw_upstream | {"auth": auth})
    assert source.credential_mode == "configured"
    with pytest.raises(ValueError, match="could not be loaded") as error:
        connect(source)
    assert str(token_file) not in str(error.value)

    token_file.write_text("test-fixed-token\n", encoding="utf-8")
    assert connect(source).transport.headers == {"X-API-Key": "test-fixed-token"}
    assert "test-fixed-token" not in repr(source)
    sample = "test-personal-token"
    with pytest.raises(ValueError, match="uses its configured token"):
        connect(source, token=sample)

    token_file.write_text("test-rotated-token\n", encoding="utf-8")
    assert connect(source).transport.headers == {"X-API-Key": "test-rotated-token"}
    token_file.write_text("malformed\nvalue\n", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be loaded"):
        connect(source)


@pytest.mark.parametrize(
    "auth",
    [
        {"token_file": "relative/token"},
        {"token": "inline-secret", "token_file": "/run/secrets/token"},
    ],
)
def test_manifest_rejects_ambiguous_mounted_credentials(raw_upstream, auth):
    raw_upstream["auth"] = {"header": "X-API-Key", "value": "{token}", **auth}
    with pytest.raises(ValidationError) as error:
        Manifest.model_validate({"version": 1, "upstreams": [raw_upstream]})
    assert "inline-secret" not in str(error.value)


@pytest.mark.parametrize("value", [None, "", 42, "fixture\r\nsecret", "clé"])
def test_configured_secret_validation_masks_the_literal(raw_upstream, value):
    raw_upstream["auth"] = {"header": "X-API-Key", "value": "{token}", "token": value}
    with pytest.raises(ValidationError) as validation:
        Manifest.model_validate({"version": 1, "upstreams": [raw_upstream]})
    assert "fixture" not in str(validation.value)
    assert "input_value" not in str(validation.value)


def test_yaml_parse_error_does_not_expose_configured_secret(tmp_path):
    path = tmp_path / "manifest.yaml"
    sample = "fixture-server-value"
    path.write_text(f"auth: {{token: '{sample}'", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid YAML") as invalid:
        load_manifest(path)
    assert sample not in str(invalid.value)
