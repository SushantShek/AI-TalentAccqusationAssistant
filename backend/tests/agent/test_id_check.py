from __future__ import annotations

import base64

import httpx
import pytest

from interview_agent.agent.api_client import AgentApiClient
from interview_agent.agent.id_check import (
    CompositeFrameSource,
    DataChannelFrameSource,
    IdCheckStep,
    VideoTrackFrameSource,
)
from interview_agent.core.models import IdvVerdictKind
from interview_agent.providers.idv.mock import MockIdv
from interview_agent.providers.storage.memory import MemoryObjectStore
from tests.agent.conftest import API_BASE

ID_FRAME = b"\xff\xd8" + bytes(range(200))
SELFIE = b"\xff\xd8" + bytes(reversed(range(200)))


class NoFrames:
    async def grab(self, kind, *, timeout_s):
        return None


class ScriptedFrames:
    def __init__(self, *frames):
        self._frames = list(frames)
        self.requests = []

    async def grab(self, kind, *, timeout_s):
        self.requests.append(kind)
        from interview_agent.agent.id_check import CapturedFrame

        data = self._frames.pop(0)
        return CapturedFrame(data=data, ext="jpg", content_type="image/jpeg") if data else None


def _step(interview_id, channel, *, idv, frames, api, store=None, attempts_done=0):
    spoken = []

    async def speak(text):
        spoken.append(text)
        return True

    step = IdCheckStep(
        interview_id=interview_id,
        region="ap-south-1",
        idv=idv,
        store=store or MemoryObjectStore(),
        vault_bucket="idv-vault-ap-south-1",
        api=api,
        channel=channel,
        frames=frames,
        speak=speak,
        attempts_done=attempts_done,
        capture_timeout_s=0.2,
    )
    return step, spoken


def _api(respx_mock, interview_id):
    route = respx_mock.post(f"{API_BASE}/agent/v1/interviews/{interview_id}/idv").mock(
        return_value=httpx.Response(201, json={})
    )
    return AgentApiClient(
        base_url=API_BASE, service_token="t", interview_id=interview_id, flush_interval_s=60
    ), route


def _bodies(route):
    return [httpx.Response(200, content=c.request.content).json() for c in route.calls]


@pytest.mark.asyncio
async def test_pass_on_first_attempt_uploads_frames(respx_mock, interview_id, channel, publisher):
    api, route = _api(respx_mock, interview_id)
    store = MemoryObjectStore()
    step, spoken = _step(
        interview_id,
        channel,
        idv=MockIdv(),
        frames=ScriptedFrames(ID_FRAME, SELFIE),
        api=api,
        store=store,
    )
    verdict = await step.run()
    assert verdict is IdvVerdictKind.PASS
    phases = [m["phase"] for m in publisher.of_type("id_capture")]
    assert phases == ["start", "hold_still", "captured", "hold_still", "captured", "done"]
    assert spoken == [
        m["hint"] for m in publisher.of_type("id_capture")
    ]  # hints are spoken and shown
    bodies = _bodies(route)
    assert len(bodies) == 1 and bodies[0]["attempt"] == 1 and bodies[0]["verdict"] == "pass"
    assert bodies[0]["id_frame_key"] == f"interviews/{interview_id}/idv/attempt-1/id.jpg"
    assert bodies[0]["selfie_frame_key"] == f"interviews/{interview_id}/idv/attempt-1/selfie.jpg"
    assert await store.get("idv-vault-ap-south-1", bodies[0]["id_frame_key"]) == ID_FRAME
    assert len(bodies[0]["payload_hash"]) == 64
    await api.aclose()


@pytest.mark.asyncio
async def test_needs_review_gets_exactly_one_retry_then_continues(
    respx_mock, interview_id, channel, publisher
):
    api, route = _api(respx_mock, interview_id)
    idv = MockIdv(force_verdict=IdvVerdictKind.NEEDS_REVIEW)
    frames = ScriptedFrames(ID_FRAME, SELFIE, ID_FRAME, SELFIE)
    step, _ = _step(interview_id, channel, idv=idv, frames=frames, api=api)
    verdict = await step.run()
    assert verdict is IdvVerdictKind.NEEDS_REVIEW
    phases = [m["phase"] for m in publisher.of_type("id_capture")]
    assert phases.count("retry") == 1 and phases[-1] == "done" and phases.count("start") == 2
    bodies = _bodies(route)
    assert [b["attempt"] for b in bodies] == [1, 2]
    assert all(
        b["verdict"] == "needs_review" and b["reason_codes"] == ["image_quality_low"]
        for b in bodies
    )
    assert bodies[1]["id_frame_key"].endswith("attempt-2/id.jpg")
    assert step.attempts_done == 2
    await api.aclose()


@pytest.mark.asyncio
async def test_fail_then_pass_on_retry(respx_mock, interview_id, channel, publisher):
    api, route = _api(respx_mock, interview_id)

    class FailThenPass(MockIdv):
        def __init__(self):
            super().__init__()
            self.n = 0

        async def verify(self, id_frame, selfie_frame, *, region):
            self.n += 1
            self._force = IdvVerdictKind.FAIL if self.n == 1 else IdvVerdictKind.PASS
            return await super().verify(id_frame, selfie_frame, region=region)

    step, _ = _step(
        interview_id,
        channel,
        idv=FailThenPass(),
        frames=ScriptedFrames(ID_FRAME, SELFIE, ID_FRAME, SELFIE),
        api=api,
    )
    assert await step.run() is IdvVerdictKind.PASS
    assert [b["verdict"] for b in _bodies(route)] == ["fail", "pass"]
    assert [m["phase"] for m in publisher.of_type("id_capture")][-2:] == ["captured", "done"]
    await api.aclose()


@pytest.mark.asyncio
async def test_resumed_attempts_leave_no_retry(respx_mock, interview_id, channel, publisher):
    api, route = _api(respx_mock, interview_id)
    step, _ = _step(
        interview_id,
        channel,
        idv=MockIdv(force_verdict=IdvVerdictKind.FAIL),
        frames=ScriptedFrames(ID_FRAME, SELFIE),
        api=api,
        attempts_done=1,
    )
    assert await step.run() is IdvVerdictKind.FAIL
    assert [b["attempt"] for b in _bodies(route)] == [2]
    assert "retry" not in [m["phase"] for m in publisher.of_type("id_capture")]
    await api.aclose()


@pytest.mark.asyncio
async def test_no_frames_is_skipped_and_reported(respx_mock, interview_id, channel, publisher):
    api, route = _api(respx_mock, interview_id)
    step, _ = _step(interview_id, channel, idv=MockIdv(), frames=NoFrames(), api=api)
    assert await step.run() is IdvVerdictKind.NEEDS_REVIEW
    phases = [m["phase"] for m in publisher.of_type("id_capture")]
    assert phases.count("skipped") == 2 and phases[-1] == "done"
    bodies = _bodies(route)
    assert [b["reason_codes"] for b in bodies] == [["capture_failed"], ["capture_failed"]]
    assert all(b["id_frame_key"] is None for b in bodies)
    await api.aclose()


@pytest.mark.asyncio
async def test_provider_error_becomes_needs_review(respx_mock, interview_id, channel):
    api, route = _api(respx_mock, interview_id)

    class Broken(MockIdv):
        async def verify(self, id_frame, selfie_frame, *, region):
            raise RuntimeError("vendor down")

    step, _ = _step(
        interview_id,
        channel,
        idv=Broken(),
        frames=ScriptedFrames(ID_FRAME, SELFIE, ID_FRAME, SELFIE),
        api=api,
    )
    assert await step.run() is IdvVerdictKind.NEEDS_REVIEW
    assert all(b["reason_codes"] == ["provider_error"] for b in _bodies(route))
    await api.aclose()


@pytest.mark.asyncio
async def test_frame_sources(channel, room):
    room.deliver(
        {
            "type": "id_frame",
            "at_ms": 1,
            "kind": "id",
            "frame_b64": base64.b64encode(ID_FRAME).decode(),
        }
    )
    dc = DataChannelFrameSource(channel)
    frame = await dc.grab("id", timeout_s=0.05)
    assert frame is not None and frame.data == ID_FRAME and frame.ext == "jpg"
    assert await dc.grab("selfie", timeout_s=0.02) is None

    import numpy as np

    calls = {"n": 0}

    async def grab_rgb():
        calls["n"] += 1
        return None if calls["n"] < 2 else np.full((16, 24, 3), 120, dtype=np.uint8)

    video = VideoTrackFrameSource(grab_rgb, settle_s=0.0, poll_s=0.01)
    frame = await video.grab("selfie", timeout_s=1.0)
    assert (
        frame is not None and frame.content_type == "image/jpeg" and frame.data[:2] == b"\xff\xd8"
    )

    composite = CompositeFrameSource([NoFrames(), DataChannelFrameSource(channel)])
    room.deliver(
        {
            "type": "id_frame",
            "at_ms": 1,
            "kind": "selfie",
            "frame_b64": base64.b64encode(SELFIE).decode(),
        }
    )
    frame = await composite.grab("selfie", timeout_s=0.2)
    assert frame is not None and frame.data == SELFIE
    assert await CompositeFrameSource([NoFrames(), NoFrames()]).grab("id", timeout_s=0.01) is None
