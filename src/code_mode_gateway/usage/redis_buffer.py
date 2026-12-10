"""Publish and consume fail-closed usage events through Redis Streams."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from code_mode_gateway.usage.events import UsageAdmission, UsageEvent, UsageOutcome

_KEY_PREFIX = "codemode:usage:{usage}:"
_GENERATION_KEY = f"{_KEY_PREFIX}generation"
_CHECKPOINT_KEY = f"{_KEY_PREFIX}checkpoint"
_STREAM_PREFIX = f"{_KEY_PREFIX}stream:"
_EMPTY_STREAM_KEY = f"{_STREAM_PREFIX}empty"
INITIAL_ID = "0-0"

_CHECK = """
local current = redis.call('GET', KEYS[1])
if not current or string.sub(current, 1, 32) ~= ARGV[1] then
    return 0
end
return redis.call('EXISTS', KEYS[2])
"""

_APPEND = """
local current = redis.call('GET', KEYS[1])
if not current or string.sub(current, 1, 32) ~= ARGV[1] then
    return false
end
return redis.call('XADD', KEYS[2], 'NOMKSTREAM', '*', unpack(ARGV, 2))
"""

# Prepare the stream before publishing its pointer. A failed initialization cannot
# leave the pointer referring to an uninitialized stream.
_ROTATE = """
local current = redis.call('GET', KEYS[1]) or ''
if current ~= ARGV[1] then
    return 0
end
if current ~= '' then
    local tail = redis.call('XREVRANGE', KEYS[2], '+', '-', 'COUNT', 1)
    if (#tail == 0 and ARGV[2] ~= '0-0') or (#tail > 0 and tail[1][1] ~= ARGV[2]) then
        return 0
    end
end
redis.call('XADD', KEYS[3], '*', 'marker', 'generation')
redis.call('SET', KEYS[1], ARGV[3])
redis.call('UNLINK', KEYS[4])
if current ~= '' then
    redis.call('UNLINK', KEYS[2])
end
return 1
"""

# A single non-identifying marker is sufficient to prove continuity after
# removing the last committed entry. This compaction must also drain a full Redis.
_TRIM = """#!lua flags=allow-oom
local current = redis.call('GET', KEYS[1])
if not current or string.sub(current, 1, 32) ~= ARGV[1]
    or redis.call('EXISTS', KEYS[2]) == 0 then
    return 0
end
local checkpoint = ARGV[1] .. ':' .. ARGV[2]
if redis.call('GET', KEYS[3]) ~= checkpoint then
    if #redis.call('XRANGE', KEYS[2], ARGV[2], ARGV[2], 'COUNT', 1) == 0 then
        return 0
    end
    redis.call('SET', KEYS[3], checkpoint)
end
redis.call('XTRIM', KEYS[2], 'MINID', ARGV[2])
redis.call('XDEL', KEYS[2], ARGV[2])
return 1
"""

type StreamEntry = tuple[str, dict[str, str]]


class UsageUnavailable(RuntimeError):  # noqa: N818
    """Redis could not confirm a usage operation."""


@dataclass(frozen=True, slots=True)
class RedisGeneration:
    """Describe a Redis stream generation and its predecessor checkpoint."""

    id: UUID
    previous_id: UUID | None
    previous_cursor: str

    def encode(self) -> str:
        """Serialize the generation pointer for atomic Redis scripts."""
        previous = self.previous_id.hex if self.previous_id is not None else ""
        return f"{self.id.hex}:{previous}:{self.previous_cursor}"

    @classmethod
    def decode(cls, value: str) -> RedisGeneration:
        """Parse a generation pointer stored in Redis."""
        generation, previous, cursor = value.split(":")
        return cls(UUID(hex=generation), UUID(hex=previous) if previous else None, cursor)


def redis_url_from_env() -> str | None:
    """Read the optional Redis URL from its file or environment setting."""
    filename = os.getenv("CODEMODE_USAGE_REDIS_URL_FILE")
    if filename:
        url = Path(filename).read_text(encoding="utf-8").strip()
        if not url:
            raise RuntimeError("The configured Redis URL file is empty.")
        return url
    return os.getenv("CODEMODE_USAGE_REDIS_URL", "").strip() or None


def _stream_key(generation: UUID) -> str:
    """Return the namespaced Redis Stream key for a generation."""
    return f"{_STREAM_PREFIX}{generation.hex}"


class RedisUsageBuffer:
    """Manage generation-safe usage events in Redis Streams."""

    def __init__(self, url: str, *, socket_timeout: float = 1.0) -> None:
        """Initialize a fail-fast asynchronous Redis client."""
        self._redis = Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=socket_timeout,
            retry=Retry(NoBackoff(), 0),
            driver_info=None,
        )

    async def generation(self) -> RedisGeneration | None:
        """Return the current stream generation or none before initialization."""
        try:
            value = await self._redis.get(_GENERATION_KEY)
            return RedisGeneration.decode(value) if value is not None else None
        except (RedisError, ValueError):
            raise UsageUnavailable("Usage stream generation unavailable.") from None

    async def _require_generation(self) -> RedisGeneration:
        """Return the current generation or raise a fail-closed error."""
        generation = await self.generation()
        if generation is None:
            raise UsageUnavailable("Usage stream generation unavailable.")
        return generation

    async def check(self) -> None:
        """Confirm that the advertised generation and stream both exist."""
        generation = await self._require_generation()
        try:
            ready = await self._redis.execute_command(
                "EVAL", _CHECK, 2, _GENERATION_KEY, _stream_key(generation.id), generation.id.hex
            )
        except RedisError:
            raise UsageUnavailable("Usage stream unavailable.") from None
        if not ready:
            raise UsageUnavailable("Usage stream unavailable.")

    async def admit(self, user_id: UUID) -> UsageAdmission:
        """Append an admission event for a principal in the current generation."""
        generation = await self._require_generation()
        admission = UsageAdmission(user_id, uuid4(), datetime.now(UTC), generation.id)
        await self._append(UsageEvent(admission, UsageOutcome.ADMITTED))
        return admission

    async def finish(
        self, admission: UsageAdmission, outcome: UsageOutcome, duration_ms: int | None = None
    ) -> None:
        """Append a terminal outcome for a prior admission."""
        if outcome is UsageOutcome.ADMITTED:
            raise ValueError("Expected a terminal usage outcome.")
        await self._append(UsageEvent(admission, outcome, duration_ms))

    async def _append(self, event: UsageEvent) -> None:
        """Atomically append an event only to its active generation."""
        generation = event.admission.generation
        arguments = [value for pair in event.fields().items() for value in pair]
        try:
            entry = await self._redis.execute_command(
                "EVAL",
                _APPEND,
                2,
                _GENERATION_KEY,
                _stream_key(generation),
                generation.hex,
                *arguments,
            )
        except RedisError:
            raise UsageUnavailable("Usage event could not be published.") from None
        if not entry:
            raise UsageUnavailable("Usage stream generation changed.")

    async def tail(self, generation: UUID) -> str:
        """Return the final entry ID in a generation or the initial cursor."""
        entries = await self._redis.xrevrange(_stream_key(generation), count=1)
        return entries[0][0] if entries else INITIAL_ID

    async def contains(self, generation: UUID, entry_id: str) -> bool:
        """Prove that a generation contains or checkpointed an entry ID."""
        key = _stream_key(generation)
        if entry_id == INITIAL_ID:
            return bool(await self._redis.exists(key))
        if await self._redis.xrange(key, min=entry_id, max=entry_id, count=1):
            return True
        proof = await self._redis.get(_CHECKPOINT_KEY)
        return proof == f"{generation.hex}:{entry_id}" and bool(await self._redis.exists(key))

    async def rotate(
        self, previous: RedisGeneration | None, expected_tail: str, replacement: RedisGeneration
    ) -> bool:
        """Atomically replace a verified stream generation."""
        return bool(
            await self._redis.execute_command(
                "EVAL",
                _ROTATE,
                4,
                _GENERATION_KEY,
                _stream_key(previous.id) if previous is not None else _EMPTY_STREAM_KEY,
                _stream_key(replacement.id),
                _CHECKPOINT_KEY,
                previous.encode() if previous is not None else "",
                expected_tail,
                replacement.encode(),
            )
        )

    async def read(
        self, generation: UUID, after: str, *, count: int, block_ms: int
    ) -> list[StreamEntry]:
        """Read a bounded batch of entries after a stream cursor."""
        response = await self._redis.xread(
            {_stream_key(generation): after}, count=count, block=block_ms
        )
        streams = cast("list[tuple[str, list[StreamEntry]]]", response)
        return streams[0][1] if streams else []

    async def trim_committed(self, generation: UUID, last_id: str) -> None:
        """Compact events through a committed entry while retaining continuity proof."""
        compacted = await self._redis.execute_command(
            "EVAL",
            _TRIM,
            3,
            _GENERATION_KEY,
            _stream_key(generation),
            _CHECKPOINT_KEY,
            generation.hex,
            last_id,
        )
        if not compacted:
            raise UsageUnavailable("Usage stream changed during compaction.")

    async def close(self) -> None:
        """Close the Redis connection pool."""
        await self._redis.aclose()
