from __future__ import annotations

from uuid import uuid4

import pytest

from interview_agent.core.models import IntegrityFlag, IntegrityFlagKind
from interview_agent.integrity.collector import IntegrityCollector


@pytest.mark.asyncio
async def test_collector_dedupes_and_caps_confidence():
    published = []

    async def publish(flag):
        published.append(flag)

    collector = IntegrityCollector(publish=publish, min_gap_ms=10_000)
    iid = uuid4()
    first = IntegrityFlag(
        interview_id=iid,
        kind=IntegrityFlagKind.SECOND_VOICE,
        start_ms=1000,
        end_ms=4000,
        confidence=0.95,
    )
    dup = IntegrityFlag(
        interview_id=iid, kind=IntegrityFlagKind.SECOND_VOICE, start_ms=5000, end_ms=8000
    )
    later = IntegrityFlag(
        interview_id=iid, kind=IntegrityFlagKind.SECOND_VOICE, start_ms=20000, end_ms=23000
    )
    other = IntegrityFlag(
        interview_id=iid, kind=IntegrityFlagKind.LEFT_FRAME, start_ms=5000, end_ms=15000
    )
    assert await collector.submit(first) is True
    assert await collector.submit(dup) is False
    assert await collector.submit(other) is True
    assert await collector.submit(later) is True
    assert [f.kind for f in published] == [
        IntegrityFlagKind.SECOND_VOICE,
        IntegrityFlagKind.LEFT_FRAME,
        IntegrityFlagKind.SECOND_VOICE,
    ]
    assert published[0].confidence == 0.7
    assert all(f.details["review_only"] is True for f in published)
    assert collector.accepted == 3 and collector.dropped == 1
