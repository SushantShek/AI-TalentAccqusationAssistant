"""Room data-channel protocol between the agent and the candidate app (docs/PROTOCOL.md).

Both sides publish JSON on topic ``interview`` with reliable delivery; every message has
``type`` and ``at_ms`` (milliseconds since the candidate joined). Unknown types are
ignored. Nothing here may carry internal information (grades, levels, flags, rubric).

:class:`TextModeChannel` is transport-agnostic: it publishes through a
:class:`DataPublisher` and is fed raw packets through :meth:`TextModeChannel.handle_raw`,
so it is unit-testable with a fake room. :func:`bind_livekit_room` wires it to a real
``rtc.Room``. When the speech providers are mocks the whole interview runs over this
channel (``candidate_text`` in, ``agent_text``/``caption`` out), so the system works with no
vendor keys at all.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import UUID

from interview_agent.core.models import InterviewState, Speaker

log = logging.getLogger(__name__)

TOPIC = "interview"
IdCapturePhase = Literal["start", "hold_still", "captured", "retry", "done", "skipped"]
IdFrameKind = Literal["id", "selfie"]
FallbackMode = Literal["voice", "text"]

AGENT_MESSAGE_TYPES = frozenset(
    {"state", "caption", "agent_text", "audio_mode", "id_capture", "nudge", "fallback", "closing"}
)
CANDIDATE_MESSAGE_TYPES = frozenset(
    {"candidate_text", "request_repeat", "request_pause", "request_stop", "device", "id_frame"}
)
WAKE = "_wake"  # internal: wakes a waiting consumer without a candidate message


# ---- identities ------------------------------------------------------------------------------


def room_name(interview_id: UUID | str) -> str:
    return f"interview-{interview_id}"


def agent_identity(interview_id: UUID | str) -> str:
    return f"agent-{interview_id}"


def candidate_identity(interview_id: UUID | str) -> str:
    return f"candidate-{interview_id}"


def interview_id_from_room(name: str) -> UUID:
    prefix = "interview-"
    if not name.startswith(prefix):
        raise ValueError(f"room {name!r} is not an interview room")
    return UUID(name[len(prefix) :])


# ---- clock -----------------------------------------------------------------------------------


class SessionClock:
    """Milliseconds since the candidate joined; zero until :meth:`start` is called."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._monotonic = monotonic
        self._start: float | None = None

    def start(self) -> None:
        if self._start is None:
            self._start = self._monotonic()

    @property
    def started(self) -> bool:
        return self._start is not None

    def now_ms(self) -> int:
        if self._start is None:
            return 0
        return int((self._monotonic() - self._start) * 1000)


# ---- transport -------------------------------------------------------------------------------


class DataPublisher(Protocol):
    async def publish_data(self, payload: bytes, *, topic: str, reliable: bool = True) -> None: ...


@dataclass(frozen=True)
class CandidateMessage:
    type: str
    at_ms: int
    received_ms: int
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return str(self.payload.get("text", ""))


class TextModeChannel:
    def __init__(
        self,
        publisher: DataPublisher,
        clock: SessionClock | None = None,
        *,
        inbox_max: int = 256,
        id_frame_max: int = 4,
    ) -> None:
        self._publisher = publisher
        self.clock = clock or SessionClock()
        self._inbox: asyncio.Queue[CandidateMessage] = asyncio.Queue(maxsize=inbox_max)
        self._id_frames: dict[str, asyncio.Queue[bytes]] = {
            "id": asyncio.Queue(maxsize=id_frame_max),
            "selfie": asyncio.Queue(maxsize=id_frame_max),
        }
        self.candidate_joined = asyncio.Event()
        self.candidate_left = asyncio.Event()
        self.camera_available: bool | None = None
        self.microphone_available: bool | None = None
        self.published = 0
        self.received = 0
        self.ignored = 0

    # ---- presence -----------------------------------------------------------------------

    def mark_candidate_joined(self) -> None:
        self.clock.start()
        self.candidate_left.clear()
        self.candidate_joined.set()

    def mark_candidate_left(self) -> None:
        self.candidate_left.set()

    # ---- agent -> candidate -------------------------------------------------------------

    async def publish(self, type_: str, **fields: Any) -> dict[str, Any]:
        if type_ not in AGENT_MESSAGE_TYPES:
            raise ValueError(f"{type_!r} is not an agent message type")
        message: dict[str, Any] = {"type": type_, "at_ms": self.clock.now_ms(), **fields}
        payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            await self._publisher.publish_data(payload, topic=TOPIC, reliable=True)
            self.published += 1
        except Exception as exc:
            log.warning("data channel publish of %s failed: %s", type_, type(exc).__name__)
        return message

    async def send_state(self, state: InterviewState) -> None:
        await self.publish("state", state=state.value)

    async def send_caption(
        self, *, speaker: Speaker, text: str, final: bool, segment_id: UUID | str
    ) -> None:
        await self.publish(
            "caption", speaker=speaker.value, text=text, final=final, segment_id=str(segment_id)
        )

    async def send_agent_text(self, text: str) -> None:
        await self.publish("agent_text", text=text)

    async def send_audio_mode(self, mode: Literal["browser", "livekit"]) -> None:
        """Tell the candidate app which component will speak interviewer turns."""
        await self.publish("audio_mode", mode=mode)

    async def send_id_capture(self, phase: IdCapturePhase, hint: str) -> None:
        await self.publish("id_capture", phase=phase, hint=hint)

    async def send_nudge(self, text: str) -> None:
        await self.publish("nudge", text=text)

    async def send_fallback(self, mode: FallbackMode) -> None:
        await self.publish("fallback", mode=mode)

    async def send_closing(self, message: str) -> None:
        await self.publish("closing", message=message)

    # ---- candidate -> agent -------------------------------------------------------------

    def handle_raw(
        self,
        data: bytes | str,
        *,
        topic: str | None = None,
        participant_identity: str | None = None,
        expected_identity: str | None = None,
    ) -> CandidateMessage | None:
        """Parse one data packet. Returns the accepted message, or None when ignored."""
        if topic is not None and topic != TOPIC:
            return None
        if expected_identity and participant_identity and participant_identity != expected_identity:
            self.ignored += 1
            return None
        try:
            raw = json.loads(data if isinstance(data, str) else data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self.ignored += 1
            return None
        if not isinstance(raw, dict):
            self.ignored += 1
            return None
        type_ = raw.get("type")
        if type_ not in CANDIDATE_MESSAGE_TYPES:
            self.ignored += 1
            return None
        received = self.clock.now_ms()
        try:
            at_ms = int(raw.get("at_ms", received))
        except (TypeError, ValueError):
            at_ms = received
        self.received += 1

        if type_ == "id_frame":
            return self._handle_id_frame(raw, at_ms, received)
        payload: dict[str, Any] = {}
        if type_ == "candidate_text":
            text = str(raw.get("text") or "").strip()
            if not text:
                self.ignored += 1
                return None
            payload["text"] = text
        elif type_ == "device":
            if "camera" in raw:
                self.camera_available = bool(raw["camera"])
                payload["camera"] = self.camera_available
            if "microphone" in raw:
                self.microphone_available = bool(raw["microphone"])
                payload["microphone"] = self.microphone_available
        message = CandidateMessage(type=type_, at_ms=at_ms, received_ms=received, payload=payload)
        self._put_inbox(message)
        return message

    def _handle_id_frame(
        self, raw: dict[str, Any], at_ms: int, received: int
    ) -> CandidateMessage | None:
        kind = raw.get("kind")
        if kind not in self._id_frames:
            self.ignored += 1
            return None
        try:
            frame = base64.b64decode(str(raw.get("frame_b64") or ""), validate=False)
        except (binascii.Error, ValueError):
            self.ignored += 1
            return None
        if not frame:
            self.ignored += 1
            return None
        queue = self._id_frames[kind]
        if queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        queue.put_nowait(frame)
        # the frame itself is never kept on the message (and never logged)
        return CandidateMessage(
            type="id_frame", at_ms=at_ms, received_ms=received, payload={"kind": kind}
        )

    def _put_inbox(self, message: CandidateMessage) -> None:
        if self._inbox.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._inbox.get_nowait()
        self._inbox.put_nowait(message)

    def wake(self) -> None:
        """Wake a consumer blocked in :meth:`next_message` (used when the engine ends a turn)."""
        self._put_inbox(CandidateMessage(type=WAKE, at_ms=self.clock.now_ms(), received_ms=0))

    async def next_message(self, timeout: float | None = None) -> CandidateMessage | None:
        try:
            if timeout is None:
                return await self._inbox.get()
            return await asyncio.wait_for(self._inbox.get(), timeout)
        except TimeoutError:
            return None

    async def next_id_frame(self, kind: IdFrameKind, timeout: float | None = None) -> bytes | None:
        try:
            if timeout is None:
                return await self._id_frames[kind].get()
            return await asyncio.wait_for(self._id_frames[kind].get(), timeout)
        except TimeoutError:
            return None

    def clear_id_frames(self) -> None:
        for queue in self._id_frames.values():
            while not queue.empty():
                queue.get_nowait()


# ---- LiveKit binding (no import of livekit needed; the room is duck-typed) -------------------


class LiveKitDataPublisher:
    def __init__(self, room: Any, *, destination_identity: str | None = None) -> None:
        self._room = room
        self._destination = destination_identity

    async def publish_data(self, payload: bytes, *, topic: str, reliable: bool = True) -> None:
        await self._room.local_participant.publish_data(
            payload,
            reliable=reliable,
            topic=topic,
            destination_identities=[self._destination] if self._destination else [],
        )


def bind_livekit_room(room: Any, channel: TextModeChannel, *, candidate: str) -> None:
    """Route the candidate's data packets and presence events into ``channel``."""

    def _on_data(packet: Any) -> None:
        participant = getattr(packet, "participant", None)
        identity = getattr(participant, "identity", None)
        channel.handle_raw(
            packet.data,
            topic=getattr(packet, "topic", None),
            participant_identity=identity,
            expected_identity=candidate,
        )

    def _on_connected(participant: Any) -> None:
        if getattr(participant, "identity", None) == candidate:
            channel.mark_candidate_joined()

    def _on_disconnected(participant: Any) -> None:
        if getattr(participant, "identity", None) == candidate:
            channel.mark_candidate_left()

    room.on("data_received", _on_data)
    room.on("participant_connected", _on_connected)
    room.on("participant_disconnected", _on_disconnected)
    for participant in getattr(room, "remote_participants", {}).values():
        _on_connected(participant)
