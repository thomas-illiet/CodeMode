"""Hash and verify service-account passwords outside the event loop."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from argon2.low_level import Type

_PASSWORD_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=19_456,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)
_KDF_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="codemode-password")
_DUMMY_HASH = (
    "$argon2id$v=19$m=19456,t=2,p=1$V3o3xmF2+2W+vbGk/AQ0AA$"
    "M1zIQcbMJ8jkK4MFHOAdXaqMpidNKlguH7/qyDy6Cwk"
)


@dataclass(frozen=True)
class PasswordVerification:
    """Report password validity and an optional upgraded password hash."""

    valid: bool
    replacement_hash: str | None = field(default=None, repr=False)


def _hash_password(password: str) -> str:
    """Compute an Argon2id hash for a plaintext password."""
    return _PASSWORD_HASHER.hash(password)


async def hash_password(password: str) -> str:
    """Hash a password without blocking the event loop."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_KDF_EXECUTOR, _hash_password, password)


def _verify_password(password_hash: str, password: str) -> PasswordVerification:
    """Verify a password and prepare a stronger replacement hash when needed."""
    try:
        _PASSWORD_HASHER.verify(password_hash, password)
    except (InvalidHashError, VerificationError):
        return PasswordVerification(valid=False)
    replacement = (
        _PASSWORD_HASHER.hash(password)
        if _PASSWORD_HASHER.check_needs_rehash(password_hash)
        else None
    )
    return PasswordVerification(valid=True, replacement_hash=replacement)


async def verify_password(password_hash: str | None, password: str) -> PasswordVerification:
    """Verify an optional stored hash without revealing whether it exists."""
    candidate = password_hash if password_hash is not None else _DUMMY_HASH
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(_KDF_EXECUTOR, _verify_password, candidate, password)
    if password_hash is None:
        return PasswordVerification(valid=False)
    return result
