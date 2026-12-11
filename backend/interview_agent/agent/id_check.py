"""The ID verification step (design doc section 11, "ID verification step").

The agent publishes ``id_capture`` messages (``start`` -> ``hold_still`` -> ``captured`` for
the ID, the same for the selfie, then ``done`` / ``retry`` / ``skipped``) with spoken hints,
captures the best frame of the candidate's video track (or accepts an ``id_frame`` data
message from the app, whichever arrives first), runs the configured :class:`IdvProvider`,
uploads the frames to the region's ID vault bucket under
``interviews/{id}/idv/attempt-{n}/{id|selfie}.{ext}`` and posts an :class:`AgentIdvIn`.
A ``needs_review`` or ``fail`` verdict gets one retry; after that the interview continues
and publishing is blocked server-side until a human resolves the check.

Frame encoding: video frames are RGB arrays from ``rtc.VideoStream``; they are encoded with
:mod:`interview_agent.agent.frames` (baseline JPEG written with numpy, PNG as fallback) so
no image library is needed. Frames are never logged and never reach the LLM.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from interview_agent.agent.frames import EncodedFrame, encode_frame
from interview_agent.api.schemas import AgentIdvIn
from interview_agent.core.models import IdvResult, IdvVerdictKind
from interview_agent.providers.base import IdvProvider, ObjectStore

if TYPE_CHECKING:
    import numpy as np

    from interview_agent.agent.api_client import AgentApiClient
    from interview_agent.agent.text_mode import IdCapturePhase, IdFrameKind, TextModeChannel

log = logging.getLogger(__name__)

SpeakFn = Callable[[str], Awaitable[bool]]
RgbGrabber = Callable[[], Awaitable["np.ndarray | None"]]

HINTS: dict[str, str] = {
    "start": (
        "Before we begin, please hold your government ID up to the camera, "
        "with the photo and text facing me."
    ),
    "hold_still": "A little closer, please, and hold it still for a moment.",
    "captured_id": "Got it, thank you.",
    "selfie": "Now please lower the ID and look straight at the camera.",
    "captured_selfie": "Thank you.",
    "retry": (
        "I could not verify that clearly. Let us try once more: please hold the ID a little "
        "closer and keep it steady."
    ),
    "done_pass": "Thank you, your ID is verified. Let us begin.",
    "done_review": (
        "Thank you. We will carry on with the interview, and a member of the team will "
        "double-check the ID afterwards."
    ),
    "skipped": (
        "We could not capture your ID just now. We will continue, and the team will verify "
        "your identity afterwards."
    ),
}


@dataclass(frozen=True)
class CapturedFrame:
    data: bytes
    ext: str
    content_type: str


class FrameSource(Protocol):
    async def grab(self, kind: IdFrameKind, *, timeout_s: float) -> CapturedFrame | None: ...


class DataChannelFrameSource:
    """Frames the candidate app sends as ``id_frame`` messages (JPEG, base64)."""

    def __init__(self, channel: TextModeChannel) -> None:
        self._channel = channel

    async def grab(self, kind: IdFrameKind, *, timeout_s: float) -> CapturedFrame | None:
        data = await self._channel.next_id_frame(kind, timeout=timeout_s)
        if not data:
            return None
        ext, content_type = (
            ("png", "image/png") if data[:4] == b"\x89PNG" else ("jpg", "image/jpeg")
        )
        return CapturedFrame(data=data, ext=ext, content_type=content_type)


class VideoTrackFrameSource:
    """Frames grabbed from the candidate's camera track and encoded locally."""

    def __init__(
        self, grab_rgb: RgbGrabber, *, settle_s: float = 2.0, poll_s: float = 0.25
    ) -> None:
        self._grab_rgb = grab_rgb
        self._settle_s = settle_s
        self._poll_s = poll_s

    async def grab(self, kind: IdFrameKind, *, timeout_s: float) -> CapturedFrame | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        await asyncio.sleep(min(self._settle_s, timeout_s))
        while True:
            rgb = await self._grab_rgb()
            if rgb is not None:
                encoded: EncodedFrame = await asyncio.to_thread(encode_frame, rgb)
                return CapturedFrame(encoded.data, encoded.ext, encoded.content_type)
            if loop.time() >= deadline:
                return None
            await asyncio.sleep(self._poll_s)


class CompositeFrameSource:
    """First source to produce a frame wins (video track or app-side capture)."""

    def __init__(self, sources: Sequence[FrameSource]) -> None:
        self._sources = list(sources)

    async def grab(self, kind: IdFrameKind, *, timeout_s: float) -> CapturedFrame | None:
        tasks = [
            asyncio.create_task(source.grab(kind, timeout_s=timeout_s)) for source in self._sources
        ]
        try:
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    with contextlib.suppress(Exception):
                        frame = task.result()
                        if frame is not None:
                            return frame
            return None
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            for task in tasks:
                with contextlib.suppress(BaseException):
                    await task


class LiveKitFrameGrabber:
    """Keeps the latest RGB frame of a ``rtc.VideoTrack``; ``latest()`` is the ``RgbGrabber``."""

    def __init__(self) -> None:
        self._latest: Any = None
        self._task: asyncio.Task[None] | None = None
        self._stream: Any = None

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, track: Any) -> None:
        if self.active:
            return
        self._task = asyncio.create_task(self._read(track), name="video-grabber")

    async def _read(self, track: Any) -> None:
        import livekit.rtc as rtc

        self._stream = rtc.VideoStream(track, format=rtc.VideoBufferType.RGB24)
        try:
            async for event in self._stream:
                self._latest = event.frame
        finally:
            with contextlib.suppress(Exception):
                await self._stream.aclose()

    async def latest(self) -> np.ndarray | None:
        frame = self._latest
        if frame is None:
            return None
        import numpy as np

        buf = np.frombuffer(frame.data, dtype=np.uint8)
        expected = frame.width * frame.height * 3
        if buf.size < expected:
            return None
        return buf[:expected].reshape(frame.height, frame.width, 3).copy()

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(BaseException):
                await self._task
            self._task = None


class IdCheckStep:
    def __init__(
        self,
        *,
        interview_id: UUID,
        region: str,
        idv: IdvProvider,
        store: ObjectStore,
        vault_bucket: str,
        api: AgentApiClient,
        channel: TextModeChannel,
        frames: FrameSource,
        speak: SpeakFn,
        attempts_done: int = 0,
        max_attempts: int = 2,
        capture_timeout_s: float = 45.0,
    ) -> None:
        self.interview_id = interview_id
        self.region = region
        self.idv = idv
        self.store = store
        self.vault_bucket = vault_bucket
        self.api = api
        self.channel = channel
        self.frames = frames
        self.speak = speak
        self.attempts_done = attempts_done
        self.max_attempts = max_attempts
        self.capture_timeout_s = capture_timeout_s
        self.results: list[IdvResult] = []

    async def _phase(self, phase: IdCapturePhase, hint: str) -> None:
        await self.channel.send_id_capture(phase, hint)
        await self.speak(hint)

    async def run(self) -> IdvVerdictKind:
        verdict = IdvVerdictKind.NEEDS_REVIEW
        attempt = self.attempts_done
        while attempt < self.max_attempts:
            attempt += 1
            verdict = await self._attempt(attempt)
            if verdict is IdvVerdictKind.PASS:
                await self._phase("done", HINTS["done_pass"])
                break
            if attempt < self.max_attempts:
                self.channel.clear_id_frames()  # the retry must capture fresh frames
                await self._phase("retry", HINTS["retry"])
                continue
            await self._phase("done", HINTS["done_review"])
        self.attempts_done = attempt
        return verdict

    async def _attempt(self, attempt: int) -> IdvVerdictKind:
        await self._phase("start", HINTS["start"])
        await self._phase("hold_still", HINTS["hold_still"])
        id_frame = await self.frames.grab("id", timeout_s=self.capture_timeout_s)
        if id_frame is None:
            return await self._capture_failed(attempt)
        await self._phase("captured", HINTS["captured_id"])
        await self._phase("hold_still", HINTS["selfie"])
        selfie = await self.frames.grab("selfie", timeout_s=self.capture_timeout_s)
        if selfie is None:
            return await self._capture_failed(attempt)
        await self._phase("captured", HINTS["captured_selfie"])

        try:
            result = await self.idv.verify(id_frame.data, selfie.data, region=self.region)
        except Exception as exc:
            log.warning("idv provider %s failed: %s", self.idv.name, type(exc).__name__)
            result = IdvResult(
                provider=self.idv.name,
                verdict=IdvVerdictKind.NEEDS_REVIEW,
                reason_codes=["provider_error"],
            )
        self.results.append(result)
        id_key, selfie_key = await asyncio.gather(
            self._upload(attempt, "id", id_frame), self._upload(attempt, "selfie", selfie)
        )
        await self._post(
            AgentIdvIn(
                attempt=attempt,
                provider=result.provider,
                verdict=result.verdict,
                reason_codes=result.reason_codes,
                match_score=result.match_score,
                id_frame_key=id_key,
                selfie_frame_key=selfie_key,
                payload_hash=result.payload_hash,
            )
        )
        return result.verdict

    async def _capture_failed(self, attempt: int) -> IdvVerdictKind:
        log.info("idv attempt %d: no frames captured", attempt)
        await self._phase("skipped", HINTS["skipped"])
        await self._post(
            AgentIdvIn(
                attempt=attempt,
                provider=self.idv.name,
                verdict=IdvVerdictKind.NEEDS_REVIEW,
                reason_codes=["capture_failed"],
            )
        )
        return IdvVerdictKind.NEEDS_REVIEW

    async def _upload(self, attempt: int, kind: str, frame: CapturedFrame) -> str | None:
        key = f"interviews/{self.interview_id}/idv/attempt-{attempt}/{kind}.{frame.ext}"
        try:
            await self.store.put(
                self.vault_bucket, key, frame.data, content_type=frame.content_type
            )
        except Exception as exc:
            log.warning("idv frame upload failed (%s): %s", kind, type(exc).__name__)
            return None
        return key

    async def _post(self, payload: AgentIdvIn) -> None:
        try:
            await self.api.post_idv(payload)
        except Exception as exc:
            log.warning("posting idv result failed: %s", type(exc).__name__)
