"""Live view plumbing: Redis pub/sub channel per interview plus a DB-derived snapshot."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import redis.asyncio as aioredis

from interview_agent.api.schemas import LiveStatus
from interview_agent.core.models import IntegrityFlag, InterviewState, utcnow
from interview_agent.db.models import InterviewRow

log = logging.getLogger(__name__)

LIVE_TTL_SECONDS = 24 * 60 * 60


def live_channel(interview_id: Any) -> str:
    return f"interview:{interview_id}:live"


def live_key(interview_id: Any) -> str:
    return f"interview:{interview_id}:live:last"


class LiveBus:
    """Thin wrapper over redis.asyncio; every call is best effort so a Redis outage never
    breaks the agent's write path."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._client: aioredis.Redis | None = None

    def client(self) -> aioredis.Redis:
        if self._client is None:
            self._client = aioredis.from_url(
                self._url, decode_responses=True, socket_connect_timeout=1.0, socket_timeout=2.0
            )
        return self._client

    async def publish(self, status: LiveStatus) -> bool:
        payload = status.model_dump_json()
        try:
            client = self.client()
            await client.publish(live_channel(status.interview_id), payload)
            await client.set(live_key(status.interview_id), payload, ex=LIVE_TTL_SECONDS)
            return True
        except Exception as exc:
            log.warning("live publish skipped: redis unavailable (%s)", type(exc).__name__)
            return False

    async def last(self, interview_id: Any) -> LiveStatus | None:
        try:
            raw = await self.client().get(live_key(interview_id))
        except Exception:
            return None
        if not raw:
            return None
        try:
            return LiveStatus.model_validate_json(raw)
        except ValueError:
            return None

    async def subscribe(self, interview_id: Any) -> AsyncIterator[LiveStatus]:
        pubsub = self.client().pubsub()
        await pubsub.subscribe(live_channel(interview_id))
        try:
            while True:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if message is None:
                    await asyncio.sleep(0)
                    continue
                data = message.get("data")
                if isinstance(data, bytes):
                    data = data.decode()
                try:
                    yield LiveStatus.model_validate_json(data)
                except ValueError:
                    continue
        finally:
            await pubsub.unsubscribe(live_channel(interview_id))
            await pubsub.aclose()

    async def ping(self) -> bool:
        try:
            return bool(await self.client().ping())
        except Exception:
            return False

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def build_live_status(
    interview: InterviewRow,
    *,
    plan_items: list[dict[str, Any]] | None,
    flags: list[IntegrityFlag],
    last_agent_text: str | None = None,
) -> LiveStatus:
    """DB fallback snapshot: derived from the last checkpoint the agent posted."""
    checkpoint = interview.last_checkpoint or {}
    active = [i for i in (plan_items or []) if not i.get("excluded")]
    active.sort(key=lambda i: i.get("order", 0))
    item_index = int(checkpoint.get("item_index", 0) or 0)
    current_topic = None
    if active and 0 <= item_index < len(active):
        current_topic = active[item_index].get("topic_name")
    level = checkpoint.get("level")
    state = InterviewState(interview.state)
    live = state in {
        InterviewState.LOBBY,
        InterviewState.ID_CHECK,
        InterviewState.INTRO,
        InterviewState.QUESTIONING,
        InterviewState.CLOSING,
    }
    elapsed = int(checkpoint.get("elapsed_ms", 0) or 0)
    if not elapsed and interview.started_at is not None:
        end = interview.ended_at or utcnow()
        elapsed = max(0, int((end - interview.started_at).total_seconds() * 1000))
    topics_done = item_index if live and state == InterviewState.QUESTIONING else 0
    if state in {InterviewState.CLOSING, InterviewState.ENDED} or (not live and active):
        topics_done = len(active) if state != InterviewState.SCHEDULED else 0
    return LiveStatus(
        interview_id=interview.id,
        state=state,
        elapsed_ms=elapsed,
        current_topic=current_topic if state == InterviewState.QUESTIONING else None,
        current_level=int(level)
        if level is not None and state == InterviewState.QUESTIONING
        else None,
        topics_done=min(topics_done, len(active)) if active else 0,
        topics_total=len(active),
        flags=flags,
        last_agent_text=last_agent_text or interview.last_agent_text,
        updated_at=utcnow(),
    )


def sse_event(event: str, data: str) -> str:
    return f"event: {event}\ndata: {data}\n\n"


def sse_comment(text: str = "keep-alive") -> str:
    return f": {text}\n\n"


def dumps(obj: Any) -> str:
    return json.dumps(obj, default=str)
