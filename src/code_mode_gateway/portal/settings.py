"""Load and validate portal runtime settings from the environment."""

from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings


class PortalSettings(BaseSettings):
    """Define validated portal, OIDC, persistence, and frontend settings."""

    portal_public_url: str = "http://localhost:8080"
    portal_mcp_url: str = "http://localhost:8081/mcp"
    portal_bind_port: int = Field(default=8080, ge=1024, le=65535)
    portal_demo: bool = False
    portal_frontend_dir: Path | None = None
    oidc_issuer: str
    oidc_client_id: str
    oidc_client_secret_file: Path
    oidc_discovery_url: str | None = None
    oidc_authorization_url: str | None = None
    oidc_token_url: str | None = None
    oidc_jwks_url: str | None = None
    codemode_manifest: Path = Path("config/demo.yaml")
    codemode_database_url_file: Path
    codemode_fernet_keyring_file: Path

    @model_validator(mode="after")
    def validate_urls(self) -> "PortalSettings":
        """Validate every configured endpoint and return these settings."""
        urls = (
            self.portal_public_url,
            self.portal_mcp_url,
            self.oidc_issuer,
            self.oidc_discovery_url,
            self.oidc_authorization_url,
            self.oidc_token_url,
            self.oidc_jwks_url,
        )
        for value in urls:
            if value is not None:
                self.validate_endpoint(value)
        if urlsplit(self.portal_public_url).path not in {"", "/"}:
            raise ValueError("the portal public URL must be an origin")
        return self

    def validate_endpoint(self, value: str) -> None:
        """Reject an endpoint that violates the configured transport policy."""
        url = urlsplit(value)
        port = url.port
        if (
            url.scheme not in ({"http", "https"} if self.portal_demo else {"https"})
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or port == 0
        ):
            raise ValueError("invalid configured endpoint URL")

    @property
    def origin(self) -> str:
        """Return the normalized public portal origin."""
        return self.portal_public_url.rstrip("/")

    @property
    def secure_cookies(self) -> bool:
        """Return whether browser cookies must use the Secure attribute."""
        return urlsplit(self.origin).scheme == "https"

    @property
    def oidc_redirect_uri(self) -> str:
        """Return the same-origin OIDC callback URI."""
        return f"{self.origin}/auth/callback"
