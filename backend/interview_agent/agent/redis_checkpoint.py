"""Checkpoint persistence for crash recovery (design doc section 10, "Agent worker crash").

The engine's :class:`Checkpoint` is written to Redis under ``interview:{id}:checkpoint``
after every turn (a single ``SET`` with a TTL, well under 5 ms). A replacement worker
loads it on start, constructs the engine with it and apologises for the pause.
``MemoryCheckpointStore`` serves tests and credential-free text-mode runs without Redis.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol
from uuid import UUID

from interview_agent.core.models import Checkpoint

log = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 24 * 60 * 60


def checkpoint_key(interview_id: UUID | str) -> str:
    return f"interview:{interview_id}:checkpoint"


class CheckpointStore(Protocol):
    async def load(self, interview_id: UUID) -> Checkpoint | None: ...

    async def save(self, checkpoint: Checkpoint) -> None: ...

    async def clear(self, interview_id: UUID) -> None: ...


class MemoryCheckpointStore:
    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    async def load(self, interview_id: UUID) -> Checkpoint | None:
        raw = self._data.get(checkpoint_key(interview_id))
        return Checkpoint.model_validate_json(raw) if raw else None

    async def save(self, checkpoint: Checkpoint) -> None:
        self._data[checkpoint_key(checkpoint.interview_id)] = checkpoint.model_dump_json()

    async def clear(self, interview_id: UUID) -> None:
        self._data.pop(checkpoint_key(interview_id), None)


class RedisCheckpointStore:
    """``redis.asyncio`` backed store. ``client`` may be any object with get/set/delete."""

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        client: Any | None = None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> None:
        if client is None:
            if not redis_url:
                raise ValueError("redis_url or client is required")
            from redis.asyncio import Redis

            client = Redis.from_url(redis_url, decode_responses=True)
        self._client = client
        self._ttl = ttl_seconds

    async def load(self, interview_id: UUID) -> Checkpoint | None:
        raw = await self._client.get(checkpoint_key(interview_id))
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        try:
            return Checkpoint.model_validate_json(raw)
        except ValueError:
            log.warning("corrupt checkpoint for interview %s ignored", interview_id)
            return None

    async def save(self, checkpoint: Checkpoint) -> None:
        await self._client.set(
            checkpoint_key(checkpoint.interview_id), checkpoint.model_dump_json(), ex=self._ttl
        )

    async def clear(self, interview_id: UUID) -> None:
        await self._client.delete(checkpoint_key(interview_id))

    async def aclose(self) -> None:
        aclose = getattr(self._client, "aclose", None) or getattr(self._client, "close", None)
        if aclose is not None:
            await aclose()
