"""Parse and validate operator-approved connector manifest configuration."""

import re
from pathlib import Path
from typing import Annotated, Literal
from unicodedata import category, normalize
from urllib.parse import urlsplit
from uuid import UUID

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

from code_mode_gateway.catalog.endpoints import endpoint_origin
from code_mode_gateway.catalog.matchers import MatchPattern, regex_matches
from code_mode_gateway.catalog.web_auth import WebAuthPolicy

type Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
type ToolName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,96}$")]
type CredentialMode = Literal["anonymous", "configured", "mtls", "personal"]
ConnectorIcon = Literal[
    "activity",
    "clock",
    "cloud",
    "code",
    "database",
    "file-text",
    "folder",
    "git-branch",
    "globe",
    "grid",
    "key",
    "layers",
    "link",
    "lock",
    "mail",
    "plug",
    "server",
    "shield",
    "terminal",
    "users",
]

_TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,96}")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}")
_HEADER_ALIAS_PUNCTUATION = re.compile(r"[^a-z0-9-]")
_RESERVED_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "alt-used",
        "connection",
        "cookie",
        "expect",
        "forwarded",
        "host",
        "http2-settings",
        "keep-alive",
        "last-event-id",
        "origin",
        "proxy",
        "referer",
        "set-cookie",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "user-agent",
        "via",
        "x-http-method",
        "x-http-method-override",
        "x-method-override",
        "x-real-ip",
        "x-remote-user",
        "x-rewrite-url",
    }
)
_RESERVED_HEADER_PREFIXES = (
    "content-",
    "mcp-",
    "proxy-",
    "sec-",
    "x-codemode-",
    "x-envoy-",
    "x-forwarded-",
    "x-original-",
)
_VALUE_SLOT = "{token}"


def _printable_ascii(value: str) -> bool:
    """Return whether a value contains only printable ASCII characters."""
    return all(" " <= character <= "~" for character in value)


def _validate_token(value: str) -> None:
    """Reject empty, padded, or non-printable upstream tokens."""
    if not value or value != value.strip() or not _printable_ascii(value):
        raise ValueError("The upstream token must contain printable ASCII characters.")


def _trim_tag(value: object) -> object:
    """Trim valid textual connector tags while preserving non-string inputs."""
    if not isinstance(value, str):
        return value
    if any(not char.isprintable() and category(char) != "Zs" for char in value):
        raise ValueError("Connector tags must contain printable text.")
    return value.strip()


type ConnectorTag = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=40), BeforeValidator(_trim_tag)
]


class OutboundAuth(BaseModel):
    """Describe a validated outbound token header and its secret source."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    header: str
    value: str = Field(max_length=256)
    token: SecretStr | None = Field(default=None, exclude_if=lambda value: value is None)
    token_file: Path | None = Field(default=None, repr=False, strict=False)

    @property
    def configured(self) -> bool:
        """Return whether authentication uses an operator-provided token."""
        return self.token is not None or self.token_file is not None

    @model_validator(mode="after")
    def token_source(self) -> "OutboundAuth":
        """Require at most one absolute configured token source."""
        if self.token_file is not None:
            if not self.token_file.is_absolute():
                raise ValueError("An upstream token file requires an absolute path.")
            if self.token is not None:
                raise ValueError("Use either an upstream token file or a fixed token.")
        return self

    @field_validator("header")
    @classmethod
    def validate_header(cls, header: str) -> str:
        """Return a safe non-reserved outbound authentication header name."""
        # Some gateways normalize HTTP field names to CGI-style variables.
        normalized = _HEADER_ALIAS_PUNCTUATION.sub("-", header.lower())
        if (
            not _HEADER_NAME.fullmatch(header)
            or normalized in _RESERVED_HEADERS
            or normalized.startswith(_RESERVED_HEADER_PREFIXES)
        ):
            raise ValueError("Configure a valid, non-reserved outbound authentication header.")
        return header

    @field_validator("value")
    @classmethod
    def validate_template(cls, template: str) -> str:
        """Return a printable header template with exactly one token slot."""
        literal = template.replace(_VALUE_SLOT, "")
        if (
            template.count(_VALUE_SLOT) != 1
            or not _printable_ascii(template)
            or template != template.strip()
            or "{" in literal
            or "}" in literal
        ):
            raise ValueError("Use a printable ASCII header value with exactly one {token}.")
        return template

    @field_validator("token")
    @classmethod
    def validate_token(cls, value: SecretStr | None) -> SecretStr:
        """Return a validated inline fixed token when the field is present."""
        if value is None:
            raise ValueError("Omit the token field for a personal upstream.")
        _validate_token(value.get_secret_value())
        return value

    def render(self, token: str) -> str:
        """Render a validated token into the configured header template."""
        _validate_token(token)
        return self.value.replace(_VALUE_SLOT, token)


class UpstreamTLS(BaseModel):
    """Describe fixed client TLS files and an optional private trust bundle."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    client_cert_file: Path = Field(repr=False)
    client_key_file: Path = Field(repr=False)
    ca_file: Path | None = Field(default=None, repr=False)

    @field_validator("client_cert_file", "client_key_file", "ca_file")
    @classmethod
    def absolute_path(cls, value: Path | None) -> Path | None:
        """Require TLS material paths to be absolute when configured."""
        if value is not None and not value.is_absolute():
            raise ValueError("Upstream TLS files require absolute paths.")
        return value


class ApprovedTool(BaseModel):
    """Select approved upstream tools by exact name, names, or regex."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: ToolName | None = Field(default=None, exclude_if=lambda value: value is None)
    names: Annotated[tuple[ToolName, ...], Field(min_length=1)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    regex: MatchPattern | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_selector(self) -> "ApprovedTool":
        """Require exactly one non-empty selector strategy."""
        selectors = self.model_fields_set & {"name", "names", "regex"}
        if len(selectors) != 1 or not (self.exact_names or self.regex):
            raise ValueError("Each allowlist entry requires exactly one name, names, or regex.")
        return self

    @property
    def exact_names(self) -> tuple[str, ...]:
        """Return all exact names represented by this selector."""
        if self.name is not None:
            return (self.name,)
        return self.names or ()

    def matches(self, name: str) -> bool:
        """Return whether a valid upstream tool name matches this selector."""
        return name in self.exact_names or (
            self.regex is not None
            and _TOOL_NAME.fullmatch(name) is not None
            and regex_matches(self.regex, name)
        )


class Upstream(BaseModel):
    """Describe one approved upstream connector and its security policy."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    id: Identifier
    url: str
    namespace: Identifier
    owner_id: UUID | None = None
    label: str | None = Field(default=None, min_length=1, max_length=80)
    description: str = Field(default="", max_length=500, strict=True)
    icon: ConnectorIcon | None = None
    tags: tuple[ConnectorTag, ...] = Field(default=(), max_length=12)
    auth: OutboundAuth | None = Field(default=None, exclude_if=lambda value: value is None)
    tls: UpstreamTLS | None = None
    web_auth: WebAuthPolicy | None = None
    adapter: Literal["generic", "atlassian", "github"] = "generic"
    required: bool = True
    timeout_seconds: float = Field(default=15, gt=0, le=30)
    allowed_tools: tuple[ApprovedTool, ...] = Field(min_length=1)

    @property
    def is_personal(self) -> bool:
        """Return whether every user must supply connector credentials."""
        return self.credential_mode == "personal"

    @property
    def is_user_scoped(self) -> bool:
        """Return whether connector availability is scoped to a user."""
        return self.owner_id is not None or self.is_personal

    @model_validator(mode="after")
    def validate_private_source(self) -> "Upstream":
        """Restrict private connectors to supported personal configurations."""
        if self.owner_id is not None and (
            self.required
            or self.auth is not None
            or self.tls is not None
            or self.adapter != "generic"
            or (self.web_auth is not None and self.web_auth.scope != "personal")
        ):
            raise ValueError("A private MCP can only use personal credentials.")
        return self

    @property
    def credential_mode(self) -> CredentialMode:
        """Return the effective credential ownership mode for the connector."""
        if self.web_auth is not None:
            if self.web_auth.scope == "personal":
                return "personal"
            return "mtls" if self.web_auth.method == "mtls" else "configured"
        if self.tls is not None:
            return "mtls"
        if self.auth is None:
            return "anonymous"
        return "configured" if self.auth.configured else "personal"

    @property
    def remote_url(self) -> str:
        """Return the concrete upstream URL including adapter requirements."""
        if self.adapter == "atlassian":
            return f"{self.url}?tools=all"
        return self.url

    @model_validator(mode="after")
    def validate_tls(self) -> "Upstream":
        """Require HTTPS and compatible fixed credentials for client TLS."""
        if self.tls is None:
            return self
        if urlsplit(self.url).scheme != "https":
            raise ValueError("Upstream mutual TLS requires an HTTPS endpoint.")
        if self.auth is not None and not self.auth.configured:
            raise ValueError("Combine upstream mutual TLS only with a fixed token.")
        return self

    @model_validator(mode="after")
    def validate_web_auth(self) -> "Upstream":
        """Restrict portal-managed authentication to compatible endpoints."""
        if self.web_auth is None:
            return self
        if self.auth is not None or self.tls is not None or self.adapter != "generic":
            raise ValueError("Portal-managed authentication requires a custom MCP endpoint.")
        if self.web_auth.method == "mtls" and urlsplit(self.url).scheme != "https":
            raise ValueError("Upstream mutual TLS requires an HTTPS endpoint.")
        return self

    @model_validator(mode="after")
    def validate_adapter(self) -> "Upstream":
        """Enforce fixed security boundaries for built-in SaaS adapters."""
        if self.adapter == "atlassian" and (
            self.url != "https://mcp.atlassian.com/v2/mcp" or self.auth is None
        ):
            raise ValueError("Atlassian requires the fixed Rovo MCP endpoint and a token header.")
        if self.adapter == "github" and (
            urlsplit(self.url).netloc != "api.githubcopilot.com"
            or not self.url.startswith("https://")
            or not urlsplit(self.url).path.endswith("/readonly")
            or self.auth is None
        ):
            raise ValueError(
                "GitHub requires its fixed-host read-only MCP endpoint and a token header."
            )
        return self

    @model_validator(mode="after")
    def unique_selectors(self) -> "Upstream":
        """Require unique exact-name and regular-expression selectors."""
        names = [name for tool in self.allowed_tools for name in tool.exact_names]
        patterns = [tool.regex for tool in self.allowed_tools if tool.regex is not None]
        if len(names) != len(set(names)) or len(patterns) != len(set(patterns)):
            raise ValueError(
                "Exact tool names and regex selectors must each be unique per upstream."
            )
        return self

    @field_validator("tags")
    @classmethod
    def unique_tags(cls, tags: tuple[str, ...]) -> tuple[str, ...]:
        """Return tags after enforcing Unicode-aware uniqueness."""
        if len({normalize("NFC", tag).casefold() for tag in tags}) != len(tags):
            raise ValueError("Connector tags must be unique regardless of case.")
        return tags

    @field_validator("auth", mode="before")
    @classmethod
    def require_explicit_auth_object(cls, value: object) -> object:
        """Require anonymous upstreams to omit the authentication field."""
        if value is None:
            raise ValueError("Omit auth for an anonymous upstream.")
        return value

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        """Return a fixed credential-free HTTP or HTTPS MCP endpoint."""
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or any(char.isspace() for char in value)
        ):
            msg = "Use a fixed HTTP(S) MCP endpoint without credentials, query or fragment."
            raise ValueError(msg)
        return value


class Manifest(BaseModel):
    """Contain the complete immutable operator-approved connector manifest."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    version: Literal[1]
    upstreams: tuple[Upstream, ...]
    custom_endpoint_origins: tuple[str, ...] = ()
    oauth_token_origins: tuple[str, ...] = ()

    @field_validator("custom_endpoint_origins")
    @classmethod
    def unique_endpoint_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Return custom origins after enforcing canonical uniqueness."""
        if len({endpoint_origin(origin, origin_only=True) for origin in values}) != len(values):
            raise ValueError("Custom endpoint origins must be distinct.")
        return values

    @field_validator("oauth_token_origins")
    @classmethod
    def unique_oauth_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """Return OAuth origins after enforcing canonical uniqueness."""
        if len({endpoint_origin(origin, origin_only=True) for origin in values}) != len(values):
            raise ValueError("OAuth token origins must be distinct.")
        return values

    @model_validator(mode="after")
    def unique_names(self) -> "Manifest":
        """Validate manifest ownership rules and connector identifier uniqueness."""
        if not (self.upstreams or self.custom_endpoint_origins):
            raise ValueError("Approve an upstream or a custom endpoint origin.")
        if any(source.web_auth is not None for source in self.upstreams):
            raise ValueError("Configure portal-managed authentication in the MCP catalog.")
        if any(source.owner_id is not None for source in self.upstreams):
            raise ValueError("Configure private MCPs in the portal.")
        ids = {source.id for source in self.upstreams}
        namespaces = {source.namespace for source in self.upstreams}
        if len(ids) != len(self.upstreams) or len(namespaces) != len(self.upstreams):
            msg = "Upstream IDs and namespaces must be unique."
            raise ValueError(msg)
        return self


def load_manifest(path: Path) -> Manifest:
    """Load and validate an approved connector manifest from YAML."""
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        raise ValueError("The upstream manifest contains invalid YAML.") from None
    return Manifest.model_validate(document)
