"""Non-secret connector policy and write-only portal credential inputs."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator

from code_mode_gateway.catalog.endpoints import MAX_ENDPOINT_LENGTH, endpoint_origin

type WebAuthMethod = Literal["bearer", "oauth", "mtls"]
type CredentialScope = Literal["shared", "personal"]
type EndpointURL = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ENDPOINT_LENGTH)
]
type TokenSecret = Annotated[SecretStr, Field(min_length=1, max_length=8192)]
type PEMSecret = Annotated[SecretStr, Field(min_length=1, max_length=16384)]

_SCOPE = re.compile(r"[\x21\x23-\x5b\x5d-\x7e]+(?: [\x21\x23-\x5b\x5d-\x7e]+)*")
_REQUIRED_FIELDS = {
    "bearer": frozenset({"token"}),
    "oauth": frozenset({"client_id", "client_secret"}),
    "mtls": frozenset({"certificate", "private_key"}),
}


class WebAuthPolicy(BaseModel):
    """Describe non-secret authentication requirements for a connector."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    method: WebAuthMethod
    scope: CredentialScope
    token_url: EndpointURL | None = None
    discovery_url: EndpointURL | None = None
    oauth_scope: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
        | None
    ) = None

    @model_validator(mode="after")
    def validate_oauth_settings(self) -> "WebAuthPolicy":
        """Validate OAuth-only settings and their fixed endpoint boundary."""
        if self.method != "oauth":
            if self.token_url is not None or self.discovery_url is not None or self.oauth_scope:
                raise ValueError("OAuth settings require OAuth client credentials.")
            return self
        if (self.token_url is None) == (self.discovery_url is None):
            raise ValueError("Enter either a token endpoint or a well-known discovery URL.")
        endpoint = self.token_url or self.discovery_url or ""
        endpoint_origin(endpoint)
        if self.discovery_url is not None and not endpoint.endswith(
            "/.well-known/openid-configuration"
        ):
            raise ValueError("Use an OpenID Connect well-known discovery URL.")
        if self.oauth_scope is not None and not _SCOPE.fullmatch(self.oauth_scope):
            raise ValueError("Enter valid OAuth scopes separated by spaces.")
        return self


class CredentialInput(BaseModel):
    """Hold write-only credential fields submitted through the portal."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    token: TokenSecret | None = None
    client_id: Annotated[SecretStr, Field(min_length=1, max_length=1024)] | None = None
    client_secret: TokenSecret | None = None
    certificate: PEMSecret | None = None
    private_key: PEMSecret | None = None
    ca_certificate: PEMSecret | None = None


class CredentialInputError(ValueError):
    """The submitted write-only material does not match the connector policy."""


def credential_payload(policy: WebAuthPolicy, credentials: CredentialInput) -> dict[str, str]:
    """Validate submitted secrets against a policy and return plaintext material."""
    payload = {name: value.get_secret_value() for name, value in credentials if value is not None}
    required = _REQUIRED_FIELDS[policy.method]
    accepted = required | {"ca_certificate"} if policy.method == "mtls" else required
    if not required <= payload.keys() <= accepted:
        raise CredentialInputError("Enter the credentials required for this authentication method.")
    if policy.method == "mtls":
        if any(
            not value.isascii() or "\0" in value or not value.strip() for value in payload.values()
        ):
            raise CredentialInputError("Upload PEM-encoded TLS files.")
    elif any(
        not value.isascii() or not value.isprintable() or not value.strip()
        for value in payload.values()
    ):
        raise CredentialInputError("Enter valid credentials without control characters.")
    if policy.method == "bearer" and " " in payload["token"]:
        raise CredentialInputError("Enter a bearer token without spaces.")
    return payload
