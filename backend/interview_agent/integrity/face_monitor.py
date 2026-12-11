"""Face-count integrity monitor (design doc section 11, "Integrity detectors").

Two layers:

* :class:`FaceMonitorLogic` is pure: feed it ``(face_count, at_ms)`` observations and it
  returns the :class:`IntegrityFlag` objects that should be raised. It raises
  ``multiple_faces`` when more than one face persists for ``multiple_faces_after_ms``
  (5 s) and ``left_frame`` when no face persists for ``left_frame_after_ms`` (10 s). One
  flag per episode; the flag's ``start_ms`` is the episode start so a reviewer can jump
  to the moment in the recording.
* :class:`FaceMonitor` is the runtime wrapper: every ``sample_interval_s`` (2 s) it asks a
  frame source for one encoded frame, runs the configured :class:`FaceDetector`, and
  forwards the resulting flags to a sink (normally the integrity collector). It knows
  nothing about LiveKit; the frame source is any coroutine returning encoded bytes.

Flags are review items with a bounded confidence; they are never verdicts.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID

from interview_agent.core.models import IntegrityFlag, IntegrityFlagKind
from interview_agent.providers.base import FaceDetector

log = logging.getLogger(__name__)

FrameGrabber = Callable[[], Awaitable[bytes | None]]
FlagSink = Callable[[IntegrityFlag], Awaitable[object]]
ClockMs = Callable[[], int]


@dataclass
class _Episode:
    since_ms: int
    flagged: bool = False
    peak_faces: int = 0


@dataclass
class FaceMonitorLogic:
    """Pure threshold logic; unit-testable with a sequence of face counts and timestamps."""

    interview_id: UUID
    multiple_faces_after_ms: int = 5_000
    left_frame_after_ms: int = 10_000
    multiple_faces_confidence: float = 0.65
    left_frame_confidence: float = 0.6
    _multi: _Episode | None = field(default=None, init=False, repr=False)
    _none: _Episode | None = field(default=None, init=False, repr=False)

    def observe(self, face_count: int, at_ms: int) -> list[IntegrityFlag]:
        flags: list[IntegrityFlag] = []
        flags.extend(self._observe_multiple(face_count, at_ms))
        flags.extend(self._observe_none(face_count, at_ms))
        return flags

    def reset(self) -> None:
        self._multi = None
        self._none = None

    # ---- internals ----------------------------------------------------------------------

    def _observe_multiple(self, face_count: int, at_ms: int) -> list[IntegrityFlag]:
        if face_count <= 1:
            self._multi = None
            return []
        if self._multi is None:
            self._multi = _Episode(since_ms=at_ms, peak_faces=face_count)
            return []
        self._multi.peak_faces = max(self._multi.peak_faces, face_count)
        if self._multi.flagged or at_ms - self._multi.since_ms < self.multiple_faces_after_ms:
            return []
        self._multi.flagged = True
        return [
            IntegrityFlag(
                interview_id=self.interview_id,
                kind=IntegrityFlagKind.MULTIPLE_FACES,
                start_ms=self._multi.since_ms,
                end_ms=at_ms,
                confidence=self.multiple_faces_confidence,
                details={"faces": self._multi.peak_faces, "review_only": True},
            )
        ]

    def _observe_none(self, face_count: int, at_ms: int) -> list[IntegrityFlag]:
        if face_count >= 1:
            self._none = None
            return []
        if self._none is None:
            self._none = _Episode(since_ms=at_ms)
            return []
        if self._none.flagged or at_ms - self._none.since_ms < self.left_frame_after_ms:
            return []
        self._none.flagged = True
        return [
            IntegrityFlag(
                interview_id=self.interview_id,
                kind=IntegrityFlagKind.LEFT_FRAME,
                start_ms=self._none.since_ms,
                end_ms=at_ms,
                confidence=self.left_frame_confidence,
                details={"review_only": True},
            )
        ]


class FaceMonitor:
    """Samples one frame every ``sample_interval_s`` and feeds the counts to the logic."""

    def __init__(
        self,
        *,
        interview_id: UUID,
        detector: FaceDetector,
        grab_frame: FrameGrabber,
        sink: FlagSink,
        clock_ms: ClockMs,
        sample_interval_s: float = 2.0,
        logic: FaceMonitorLogic | None = None,
    ) -> None:
        self._detector = detector
        self._grab = grab_frame
        self._sink = sink
        self._clock = clock_ms
        self._interval = sample_interval_s
        self.logic = logic or FaceMonitorLogic(interview_id=interview_id)
        self._task: asyncio.Task[None] | None = None
        self.samples = 0
        self.errors = 0

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="face-monitor")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def sample_once(self) -> list[IntegrityFlag]:
        """Grab one frame, detect, update the logic and forward flags. Exposed for tests."""
        frame = await self._grab()
        if frame is None:
            return []
        try:
            faces = await self._detector.detect(frame)
        except Exception:
            self.errors += 1
            log.warning("face detector failed (count=%d)", self.errors)
            return []
        self.samples += 1
        flags = self.logic.observe(len(faces), self._clock())
        for flag in flags:
            await self._sink(flag)
        return flags

    async def _run(self) -> None:
        while True:
            try:
                await self.sample_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.errors += 1
                log.warning("face monitor sample failed (count=%d)", self.errors)
            await asyncio.sleep(self._interval)
