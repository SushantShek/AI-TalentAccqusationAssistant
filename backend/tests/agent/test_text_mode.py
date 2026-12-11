from __future__ import annotations

import base64
import json

import pytest

from interview_agent.agent.text_mode import (
    AGENT_MESSAGE_TYPES,
    agent_identity,
    candidate_identity,
    interview_id_from_room,
    room_name,
)
from interview_agent.core.models import InterviewState, Speaker


def test_identities(interview_id):
    assert room_name(interview_id) == f"interview-{interview_id}"
    assert agent_identity(interview_id) == f"agent-{interview_id}"
    assert candidate_identity(interview_id) == f"candidate-{interview_id}"
    assert interview_id_from_room(room_name(interview_id)) == interview_id
    with pytest.raises(ValueError):
        interview_id_from_room("lobby-123")


@pytest.mark.asyncio
async def test_agent_messages_follow_protocol(channel, publisher, monotonic):
    monotonic.advance(1.5)
    await channel.send_state(InterviewState.ID_CHECK)
    await channel.send_caption(speaker=Speaker.AGENT, text="Hel", final=False, segment_id="seg-1")
    await channel.send_caption(speaker=Speaker.AGENT, text="Hello.", final=True, segment_id="seg-1")
    await channel.send_agent_text("Hello.")
    await channel.send_audio_mode("browser")
    await channel.send_id_capture("start", "Please hold your ID up.")
    await channel.send_nudge("Are you still there?")
    await channel.send_fallback("text")
    await channel.send_closing("Thanks.")
    types = publisher.types()
    assert types == [
        "state",
        "caption",
        "caption",
        "agent_text",
        "audio_mode",
        "id_capture",
        "nudge",
        "fallback",
        "closing",
    ]
    assert set(types) <= AGENT_MESSAGE_TYPES
    assert all(m["at_ms"] == 1500 for m in publisher.messages)
    assert publisher.messages[0] == {"type": "state", "at_ms": 1500, "state": "id_check"}
    assert publisher.messages[1] == {
        "type": "caption",
        "at_ms": 1500,
        "speaker": "agent",
        "text": "Hel",
        "final": False,
        "segment_id": "seg-1",
    }
    assert publisher.messages[5] == {
        "type": "id_capture",
        "at_ms": 1500,
        "phase": "start",
        "hint": "Please hold your ID up.",
    }
    assert publisher.messages[7] == {"type": "fallback", "at_ms": 1500, "mode": "text"}
    assert publisher.messages[8] == {"type": "closing", "at_ms": 1500, "message": "Thanks."}
    with pytest.raises(ValueError):
        await channel.publish("grade", value=3)  # internal information never goes on the channel
    publisher.fail = True
    await channel.send_nudge("still fine")  # a failed publish is logged, not raised


@pytest.mark.asyncio
async def test_candidate_messages_are_routed(channel, room, monotonic):
    assert (
        room.deliver({"type": "candidate_text", "at_ms": 10, "text": "  I used Redis.  "}).text
        == "I used Redis."
    )
    assert room.deliver({"type": "request_repeat", "at_ms": 11}) is not None
    assert room.deliver({"type": "request_pause", "at_ms": 12}) is not None
    assert (
        room.deliver({"type": "device", "at_ms": 13, "camera": False, "microphone": True})
        is not None
    )
    assert channel.camera_available is False and channel.microphone_available is True
    assert room.deliver({"type": "request_stop", "at_ms": 14}) is not None
    received = [await channel.next_message(timeout=0.01) for _ in range(5)]
    assert [m.type for m in received] == [
        "candidate_text",
        "request_repeat",
        "request_pause",
        "device",
        "request_stop",
    ]
    assert received[0].at_ms == 10 and received[3].payload == {"camera": False, "microphone": True}
    assert await channel.next_message(timeout=0.01) is None
    channel.wake()
    assert (await channel.next_message(timeout=0.01)).type == "_wake"


@pytest.mark.asyncio
async def test_ignored_packets(channel, room):
    assert room.deliver({"type": "grade_me", "at_ms": 1}) is None  # unknown type
    assert (
        room.deliver({"type": "candidate_text", "at_ms": 1, "text": "hi"}, identity="observer-1")
        is None
    )
    assert room.deliver({"type": "candidate_text", "at_ms": 1, "text": "hi"}, topic="chat") is None
    assert room.deliver({"type": "candidate_text", "at_ms": 1, "text": "   "}) is None
    assert channel.handle_raw(b"\xff\xfe not json", topic="interview") is None
    assert channel.handle_raw(json.dumps([1, 2]).encode(), topic="interview") is None
    assert (
        channel.handle_raw(
            json.dumps({"type": "id_frame", "kind": "passport", "frame_b64": "AAAA"}).encode()
        )
        is None
    )
    assert channel.ignored == 6
    assert await channel.next_message(timeout=0.01) is None


@pytest.mark.asyncio
async def test_id_frames_are_queued_not_retained(channel, room):
    frame = b"\xff\xd8" + bytes(range(256))
    msg = room.deliver(
        {
            "type": "id_frame",
            "at_ms": 5,
            "kind": "id",
            "frame_b64": base64.b64encode(frame).decode(),
        }
    )
    assert msg is not None and msg.payload == {"kind": "id"} and "frame_b64" not in msg.payload
    assert await channel.next_message(timeout=0.01) is None  # frames do not enter the inbox
    assert await channel.next_id_frame("id", timeout=0.01) == frame
    assert await channel.next_id_frame("selfie", timeout=0.01) is None
    for i in range(6):  # bounded queue keeps the newest frames
        room.deliver(
            {
                "type": "id_frame",
                "at_ms": i,
                "kind": "selfie",
                "frame_b64": base64.b64encode(bytes([i]) * 8).decode(),
            }
        )
    assert await channel.next_id_frame("selfie", timeout=0.01) == bytes([2]) * 8
    channel.clear_id_frames()
    assert await channel.next_id_frame("selfie", timeout=0.01) is None


def test_presence_starts_clock(publisher):
    from interview_agent.agent.text_mode import SessionClock, TextModeChannel

    ch = TextModeChannel(publisher, SessionClock())
    assert ch.clock.now_ms() == 0 and not ch.candidate_joined.is_set()
    ch.mark_candidate_joined()
    assert ch.clock.started and ch.candidate_joined.is_set()
    ch.mark_candidate_left()
    assert ch.candidate_left.is_set()
