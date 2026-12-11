from __future__ import annotations

from uuid import uuid4

import pytest

from interview_agent.core.models import IntegrityFlagKind
from interview_agent.integrity.face_monitor import FaceMonitor, FaceMonitorLogic
from interview_agent.providers.face.mock import MockFaceDetector


def kinds(flags):
    return [f.kind for f in flags]


def test_multiple_faces_requires_five_seconds():
    logic = FaceMonitorLogic(interview_id=uuid4())
    assert logic.observe(2, 0) == []
    assert logic.observe(2, 2000) == []
    assert logic.observe(2, 4000) == []
    flags = logic.observe(2, 6000)
    assert kinds(flags) == [IntegrityFlagKind.MULTIPLE_FACES]
    assert flags[0].start_ms == 0 and flags[0].end_ms == 6000
    assert flags[0].confidence <= 0.7 and flags[0].details["review_only"] is True
    # one flag per episode
    assert logic.observe(3, 8000) == []
    # episode ends and a new one starts from scratch
    assert logic.observe(1, 10000) == []
    assert logic.observe(2, 12000) == []
    assert logic.observe(2, 16000) == []
    assert kinds(logic.observe(2, 18000)) == [IntegrityFlagKind.MULTIPLE_FACES]


def test_brief_second_face_does_not_flag():
    logic = FaceMonitorLogic(interview_id=uuid4())
    assert logic.observe(2, 0) == []
    assert logic.observe(2, 2000) == []
    assert logic.observe(1, 4000) == []
    assert logic.observe(2, 6000) == []
    assert logic.observe(2, 8000) == []
    assert logic.observe(1, 10000) == []


def test_left_frame_requires_ten_seconds():
    logic = FaceMonitorLogic(interview_id=uuid4())
    for t in range(0, 10000, 2000):
        assert logic.observe(0, t) == []
    flags = logic.observe(0, 10000)
    assert kinds(flags) == [IntegrityFlagKind.LEFT_FRAME]
    assert flags[0].start_ms == 0
    assert logic.observe(0, 12000) == []
    assert logic.observe(1, 14000) == []


@pytest.mark.asyncio
async def test_face_monitor_wrapper_samples_detector(monotonic, clock):
    frames = iter([b"TWOFACES" + b"x" * 64] * 4)
    sink_calls = []

    async def grab():
        return next(frames, None)

    async def sink(flag):
        sink_calls.append(flag)

    monitor = FaceMonitor(
        interview_id=uuid4(),
        detector=MockFaceDetector(),
        grab_frame=grab,
        sink=sink,
        clock_ms=clock.now_ms,
    )
    for _ in range(4):
        await monitor.sample_once()
        monotonic.advance(2.0)
    assert monitor.samples == 4
    assert [f.kind for f in sink_calls] == [IntegrityFlagKind.MULTIPLE_FACES]
    # a missing frame is skipped quietly
    assert await monitor.sample_once() == []
