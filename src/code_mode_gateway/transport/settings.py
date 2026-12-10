"""Define validated environment settings for gateway deployments."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

type Profile = Literal["code", "search-only"]
type AuthMode = Literal["bearer", "trusted_header"]


class Settings(BaseSettings):
    """Configure a gateway profile and its public HTTP boundaries."""

    model_config = SettingsConfigDict(env_prefix="CODEMODE_")

    manifest: Path = Path("config/demo.yaml")
    profile: Profile = "code"
    port: int = Field(default=8080, ge=1024, le=65535)
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    allowed_origins: list[str] = Field(default_factory=list)
    otlp_enabled: bool = False


class ManagedSettings(Settings):
    """Configure persistence, authentication, and TLS for managed gateways."""

    auth_mode: AuthMode
    database_url: SecretStr | None = None
    database_url_file: Path | None = None
    fernet_keyring_file: Path
    trusted_source: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}$")
    mcp_tls_cert_file: Path | None = None
    mcp_tls_key_file: Path | None = None
    mcp_client_ca_file: Path | None = None

    @model_validator(mode="after")
    def validate_auth(self) -> "ManagedSettings":
        """Validate database, transport TLS, and authentication combinations."""
        if (self.database_url is None) == (self.database_url_file is None):
            raise ValueError("Configure exactly one database URL source.")
        if (self.mcp_tls_cert_file is None) != (self.mcp_tls_key_file is None):
            raise ValueError("TLS requires both a certificate and a private key.")
        if self.auth_mode == "trusted_header":
            if not (self.trusted_source and self.mcp_tls_cert_file and self.mcp_client_ca_file):
                raise ValueError("Trusted header authentication requires a source and mTLS.")
        elif self.trusted_source is not None or self.mcp_client_ca_file is not None:
            raise ValueError("Trusted source settings require trusted header authentication.")
        return self

    def resolve_database_url(self) -> str:
        """Return the database URL from the configured secret source."""
        if self.database_url_file is not None:
            return self.database_url_file.read_text(encoding="utf-8").strip()
        if self.database_url is not None:
            return self.database_url.get_secret_value()
        raise ValueError("Configure a database URL.")
