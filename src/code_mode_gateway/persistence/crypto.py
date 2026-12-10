"""Fernet secrets bound to their usage and owning database record."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

_KEY_ID = re.compile(r"[A-Za-z0-9._-]{1,64}\Z")


class SecretUnavailableError(ValueError):
    """A database secret cannot be verified or decrypted."""


@dataclass(frozen=True)
class EncryptedSecret:
    """Contain ciphertext and the key identifier required to decrypt it."""

    key_id: str
    ciphertext: bytes


class FernetKeyring:
    """Encrypt, decrypt, and rotate record-bound secrets with ordered keys."""

    def __init__(self, keys: Mapping[str, str | bytes]) -> None:
        """Initialize a keyring whose first key is active for encryption."""
        if not keys or any(not _KEY_ID.fullmatch(key_id) for key_id in keys):
            raise ValueError("Invalid Fernet keyring configuration.")
        try:
            self._keys = {key_id: Fernet(value) for key_id, value in keys.items()}
        except (ValueError, TypeError):
            raise ValueError("Invalid Fernet keyring configuration.") from None
        self.active_id = next(iter(self._keys))
        self._ring = MultiFernet(list(self._keys.values()))

    @classmethod
    def from_file(cls, path: str | Path) -> "FernetKeyring":
        """Load an ordered Fernet key mapping from a JSON file."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (ValueError, OSError):
            raise ValueError("Unable to load the Fernet keyring.") from None
        if not isinstance(data, dict) or any(not isinstance(value, str) for value in data.values()):
            raise ValueError("Expected an object with encoded Fernet keys in priority order.")
        return cls(data)

    def encrypt(self, secret: Mapping[str, Any], *, binding: str) -> EncryptedSecret:
        """Encrypt a JSON-compatible secret bound to its database context."""
        body = json.dumps(
            {"version": 1, "binding": binding, "secret": dict(secret)},
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        return EncryptedSecret(self.active_id, self._ring.encrypt(body))

    def decrypt(self, ciphertext: bytes, *, key_id: str, binding: str) -> dict[str, Any]:
        """Decrypt and verify a secret against its key and context binding."""
        try:
            body = json.loads(self._keys[key_id].decrypt(ciphertext))
        except (InvalidToken, KeyError, ValueError, UnicodeError):
            raise SecretUnavailableError("The stored secret could not be verified.") from None
        if (
            not isinstance(body, dict)
            or body.get("version") != 1
            or body.get("binding") != binding
            or not isinstance(body.get("secret"), dict)
        ):
            raise SecretUnavailableError("The stored secret could not be verified.")
        return body["secret"]

    def rotate(self, ciphertext: bytes, *, key_id: str, binding: str) -> EncryptedSecret:
        """Re-encrypt verified ciphertext with the active key."""
        self.decrypt(ciphertext, key_id=key_id, binding=binding)
        return EncryptedSecret(self.active_id, self._ring.rotate(ciphertext))


def connection_binding(record_id: UUID, principal_id: UUID, connector_id: str) -> str:
    """Build the encryption binding for a member connector credential."""
    return f"connection:{record_id}:{principal_id}:{connector_id}"


def catalog_binding(connector_id: str) -> str:
    """Build the encryption binding for shared catalog credentials."""
    return f"catalog-credential:{connector_id}"


def oauth_binding(
    state: bytes,
    browser: bytes,
    purpose: str,
    principal_id: UUID | None,
    connector_id: str | None,
) -> str:
    """Build the encryption binding for a pending OAuth verifier."""
    return f"oauth:{purpose}:{state.hex()}:{browser.hex()}:{principal_id}:{connector_id}"
