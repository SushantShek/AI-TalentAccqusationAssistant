"""Async client for the agent routes of the API (``/agent/v1/interviews/{id}/...``).

Authenticated with the service token. Transcript segments, turn evaluations and integrity
flags are batched and posted every ``flush_interval_s`` (2 s) or as soon as ``max_items``
(20) are pending, whichever comes first; state changes, IDV results and the recording are
posted immediately. Transient failures (connection errors, 5xx, 429) are retried with
tenacity; a batch that still fails is re-queued once so a short API blip loses nothing.

This module never logs transcript text, frames or any PII: only counts and identifiers.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any
from uuid import UUID

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from interview_agent.api.schemas import (
    AgentBatchIn,
    AgentContextOut,
    AgentIdvIn,
    AgentModeOut,
    AgentQAContextOut,
    AgentQAResultIn,
    AgentRecordingIn,
)
from interview_agent.core.models import (
    Checkpoint,
    IntegrityFlag,
    InterviewState,
    TranscriptSegment,
    TurnEvaluation,
)

log = logging.getLogger(__name__)

MAX_QUEUED_ITEMS = 5_000


class RetryableApiError(Exception):
    """A 5xx or 429 response: worth retrying."""


class ApiError(Exception):
    """A non-retryable API failure (4xx other than 429)."""

    def __init__(self, status_code: int, path: str) -> None:
        super().__init__(f"agent api {path} returned {status_code}")
        self.status_code = status_code


class AgentApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        service_token: str,
        interview_id: UUID,
        client: httpx.AsyncClient | None = None,
        flush_interval_s: float = 2.0,
        max_items: int = 20,
        max_attempts: int = 4,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = service_token
        self.interview_id = interview_id
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=3.0))
        self._flush_interval_s = flush_interval_s
        self._max_items = max_items
        self._max_attempts = max_attempts

        self._segments: list[TranscriptSegment] = []
        self._evaluations: list[dict[str, Any]] = []
        self._flags: list[IntegrityFlag] = []
        self._state_hint: InterviewState | None = None
        self._checkpoint: dict[str, Any] | None = None
        self._last_agent_text: str | None = None
        self._flush_lock = asyncio.Lock()
        self._flush_task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self.batches_posted = 0
        self.batches_failed = 0

    # ---- plumbing -------------------------------------------------------------------------

    def _url(self, suffix: str) -> str:
        return f"{self._base_url}/agent/v1/interviews/{self.interview_id}{suffix}"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}

    async def _request(
        self,
        method: str,
        suffix: str,
        json: Any | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        path = f"/agent/v1/interviews/{{id}}{suffix}"
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self._max_attempts),
            wait=wait_exponential(multiplier=0.2, max=2.0),
            retry=retry_if_exception_type((httpx.TransportError, RetryableApiError)),
            reraise=True,
        ):
            with attempt:
                resp = await self._client.request(
                    method,
                    self._url(suffix),
                    json=json,
                    headers=self._headers(),
                    timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
                )
                if resp.status_code >= 500 or resp.status_code == 429:
                    raise RetryableApiError(f"{path}: {resp.status_code}")
                if resp.status_code >= 400:
                    raise ApiError(resp.status_code, path)
                return resp
        raise RuntimeError("unreachable")  # pragma: no cover

    # ---- immediate calls ------------------------------------------------------------------

    async def fetch_context(self) -> AgentContextOut:
        # The API generates the interview plan on first call (an LLM run, up to ~60 s).
        resp = await self._request("GET", "/context", timeout=90.0)
        return AgentContextOut.model_validate(resp.json())

    async def fetch_mode(self) -> AgentModeOut:
        """Which flow to run for this room (per-interview choice, else the API's default)."""
        resp = await self._request("GET", "/mode")
        return AgentModeOut.model_validate(resp.json())

    async def fetch_qa_context(self) -> AgentQAContextOut:
        resp = await self._request("GET", "/qa-context")
        return AgentQAContextOut.model_validate(resp.json())

    async def post_qa_result(self, payload: AgentQAResultIn) -> None:
        await self._request("POST", "/qa-result", json=payload.model_dump(mode="json"))

    async def post_state(self, state: InterviewState) -> None:
        await self._request("POST", "/state", json={"state": state.value})
        log.info("interview %s state -> %s", self.interview_id, state.value)

    async def post_idv(self, payload: AgentIdvIn) -> None:
        await self._request("POST", "/idv", json=payload.model_dump(mode="json"))
        log.info(
            "interview %s idv attempt %d -> %s", self.interview_id, payload.attempt, payload.verdict
        )

    async def post_recording(self, payload: AgentRecordingIn) -> None:
        await self._request("POST", "/recording", json=payload.model_dump(mode="json"))
        log.info("interview %s recording posted (egress=%s)", self.interview_id, payload.egress_id)

    # ---- batching -------------------------------------------------------------------------

    @property
    def pending_items(self) -> int:
        return len(self._segments) + len(self._evaluations) + len(self._flags)

    def _after_enqueue(self) -> None:
        total = self.pending_items
        if total > MAX_QUEUED_ITEMS:
            # keep the newest items; an API outage must not exhaust worker memory
            overflow = total - MAX_QUEUED_ITEMS
            dropped = min(overflow, len(self._flags))
            del self._flags[:dropped]
            overflow -= dropped
            if overflow > 0:
                del self._segments[:overflow]
            log.warning(
                "agent api queue overflow; dropped %d oldest items", total - MAX_QUEUED_ITEMS
            )
        if self.pending_items >= self._max_items:
            self._wake.set()

    def enqueue_segment(self, segment: TranscriptSegment) -> None:
        self._segments.append(segment)
        self._after_enqueue()

    def enqueue_evaluation(self, evaluation: TurnEvaluation | dict[str, Any]) -> None:
        data = (
            evaluation.model_dump(mode="json")
            if isinstance(evaluation, TurnEvaluation)
            else dict(evaluation)
        )
        self._evaluations.append(data)
        self._after_enqueue()

    def enqueue_flag(self, flag: IntegrityFlag) -> None:
        self._flags.append(flag)
        self._after_enqueue()

    def set_state_hint(self, state: InterviewState) -> None:
        self._state_hint = state

    def set_checkpoint(self, checkpoint: Checkpoint) -> None:
        self._checkpoint = checkpoint.model_dump(mode="json")

    def set_last_agent_text(self, text: str) -> None:
        self._last_agent_text = text

    def _take_batch(self) -> AgentBatchIn | None:
        if (
            not self.pending_items
            and self._state_hint is None
            and self._checkpoint is None
            and self._last_agent_text is None
        ):
            return None
        room = self._max_items
        n_seg = min(room, len(self._segments))
        room -= n_seg
        n_eval = min(room, len(self._evaluations))
        room -= n_eval
        n_flag = min(room, len(self._flags))
        batch = AgentBatchIn(
            segments=self._segments[:n_seg],
            evaluations=self._evaluations[:n_eval],
            flags=self._flags[:n_flag],
            state=self._state_hint,
            checkpoint=self._checkpoint,
            last_agent_text=self._last_agent_text,
        )
        del self._segments[:n_seg]
        del self._evaluations[:n_eval]
        del self._flags[:n_flag]
        self._state_hint = None
        self._checkpoint = None
        self._last_agent_text = None
        return batch

    def _requeue(self, batch: AgentBatchIn) -> None:
        self._segments[:0] = batch.segments
        self._evaluations[:0] = batch.evaluations
        self._flags[:0] = batch.flags
        if self._state_hint is None:
            self._state_hint = batch.state
        if self._checkpoint is None:
            self._checkpoint = batch.checkpoint
        if self._last_agent_text is None:
            self._last_agent_text = batch.last_agent_text

    async def flush(self) -> int:
        """Post everything pending (in batches of ``max_items``). Returns batches posted."""
        posted = 0
        async with self._flush_lock:
            while True:
                batch = self._take_batch()
                if batch is None:
                    return posted
                try:
                    await self._request("POST", "/events", json=batch.model_dump(mode="json"))
                except (httpx.HTTPError, RetryableApiError, ApiError) as exc:
                    self.batches_failed += 1
                    log.warning(
                        "agent batch post failed (%s): %d segments, %d evaluations, %d flags",
                        type(exc).__name__,
                        len(batch.segments),
                        len(batch.evaluations),
                        len(batch.flags),
                    )
                    if not isinstance(exc, ApiError):
                        self._requeue(batch)
                    return posted
                self.batches_posted += 1
                posted += 1

    def start(self) -> None:
        if self._flush_task is None:
            self._flush_task = asyncio.create_task(self._flush_loop(), name="agent-api-flush")

    async def _flush_loop(self) -> None:
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._flush_interval_s)
            self._wake.clear()
            try:
                await self.flush()
            except Exception:  # pragma: no cover - defensive
                log.exception("agent batch flush loop error")

    async def aclose(self) -> None:
        if self._flush_task is not None:
            self._flush_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._flush_task
            self._flush_task = None
        with contextlib.suppress(Exception):
            await self.flush()
        if self._owns_client:
            await self._client.aclose()
