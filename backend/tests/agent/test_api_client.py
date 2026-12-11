from __future__ import annotations

import asyncio
import logging
from uuid import uuid4

import httpx
import pytest

from interview_agent.agent.api_client import AgentApiClient, ApiError
from interview_agent.api.schemas import AgentIdvIn, AgentRecordingIn
from interview_agent.core.models import (
    Checkpoint,
    IdvVerdictKind,
    IntegrityFlag,
    IntegrityFlagKind,
    InterviewState,
    Speaker,
    TranscriptSegment,
)
from tests.agent.conftest import API_BASE, make_context

SECRET_TEXT = "my answer about consistent hashing is secret"


def segment(iid, text=SECRET_TEXT):
    return TranscriptSegment(
        interview_id=iid, speaker=Speaker.CANDIDATE, text=text, start_ms=0, end_ms=1000
    )


def make_client(iid, **kw):
    return AgentApiClient(
        base_url=API_BASE, service_token="svc-token", interview_id=iid, flush_interval_s=60, **kw
    )


@pytest.mark.asyncio
async def test_fetch_context_sends_service_token(respx_mock, interview_id):
    ctx = make_context(interview_id)
    route = respx_mock.get(f"{API_BASE}/agent/v1/interviews/{interview_id}/context").mock(
        return_value=httpx.Response(200, json=ctx.model_dump(mode="json"))
    )
    client = make_client(interview_id)
    fetched = await client.fetch_context()
    assert fetched.candidate_first_name == "Asha" and fetched.plan.items[0].topic_name == "Caching"
    assert route.calls[0].request.headers["authorization"] == "Bearer svc-token"
    await client.aclose()


@pytest.mark.asyncio
async def test_batches_split_at_twenty_items(respx_mock, interview_id):
    events = respx_mock.post(f"{API_BASE}/agent/v1/interviews/{interview_id}/events").mock(
        return_value=httpx.Response(200, json={})
    )
    client = make_client(interview_id)
    for i in range(25):
        client.enqueue_segment(segment(interview_id, f"s{i}"))
    client.enqueue_flag(
        IntegrityFlag(
            interview_id=interview_id, kind=IntegrityFlagKind.LEFT_FRAME, start_ms=0, end_ms=10_000
        )
    )
    client.set_checkpoint(
        Checkpoint(interview_id=interview_id, state=InterviewState.QUESTIONING, plan_version=1)
    )
    client.set_last_agent_text("What is a cache?")
    assert client.pending_items == 26
    posted = await client.flush()
    assert posted == 2 and events.call_count == 2
    first = events.calls[0].request
    body = httpx.Response(200, content=first.content).json()
    assert len(body["segments"]) == 20 and body["checkpoint"]["state"] == "questioning"
    assert body["last_agent_text"] == "What is a cache?"
    body2 = httpx.Response(200, content=events.calls[1].request.content).json()
    assert len(body2["segments"]) == 5 and len(body2["flags"]) == 1 and body2["checkpoint"] is None
    assert client.pending_items == 0
    await client.aclose()


@pytest.mark.asyncio
async def test_timer_flush_and_max_items_wake(respx_mock, interview_id):
    events = respx_mock.post(f"{API_BASE}/agent/v1/interviews/{interview_id}/events").mock(
        return_value=httpx.Response(200, json={})
    )
    client = AgentApiClient(
        base_url=API_BASE, service_token="t", interview_id=interview_id, flush_interval_s=0.05
    )
    client.start()
    client.enqueue_segment(segment(interview_id, "one"))
    await asyncio.sleep(0.2)
    assert events.call_count == 1
    for i in range(20):
        client.enqueue_evaluation({"segment_id": str(uuid4()), "n": i})
    await asyncio.sleep(0.05)
    assert events.call_count == 2
    await client.aclose()


@pytest.mark.asyncio
async def test_retries_transient_errors_and_requeues_on_failure(respx_mock, interview_id):
    url = f"{API_BASE}/agent/v1/interviews/{interview_id}/events"
    events = respx_mock.post(url).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={})]
    )
    client = make_client(interview_id, max_attempts=3)
    client.enqueue_segment(segment(interview_id))
    assert await client.flush() == 1
    assert events.call_count == 2 and client.batches_posted == 1

    events.mock(side_effect=httpx.ConnectError("down"))
    client.enqueue_segment(segment(interview_id, "later"))
    assert await client.flush() == 0
    assert client.pending_items == 1 and client.batches_failed == 1  # re-queued

    events.mock(return_value=httpx.Response(422, json={"detail": "bad"}))
    assert await client.flush() == 0
    assert client.pending_items == 0  # a 4xx batch is dropped, not retried forever
    await client.aclose()


@pytest.mark.asyncio
async def test_state_idv_recording_posts(respx_mock, interview_id):
    base = f"{API_BASE}/agent/v1/interviews/{interview_id}"
    state = respx_mock.post(f"{base}/state").mock(return_value=httpx.Response(200, json={}))
    idv = respx_mock.post(f"{base}/idv").mock(return_value=httpx.Response(201, json={}))
    rec = respx_mock.post(f"{base}/recording").mock(return_value=httpx.Response(201, json={}))
    client = make_client(interview_id)
    await client.post_state(InterviewState.ID_CHECK)
    await client.post_idv(
        AgentIdvIn(attempt=1, provider="mock", verdict=IdvVerdictKind.PASS, payload_hash="abc")
    )
    await client.post_recording(AgentRecordingIn(bucket="b", object_key="k", egress_id="EG_1"))
    assert httpx.Response(200, content=state.calls[0].request.content).json() == {
        "state": "id_check"
    }
    assert httpx.Response(200, content=idv.calls[0].request.content).json()["verdict"] == "pass"
    assert rec.called
    respx_mock.post(f"{base}/state").mock(
        return_value=httpx.Response(409, json={"detail": "conflict"})
    )
    with pytest.raises(ApiError):
        await client.post_state(InterviewState.PUBLISHED)
    await client.aclose()


@pytest.mark.asyncio
async def test_never_logs_transcript_text(respx_mock, interview_id, caplog):
    respx_mock.post(f"{API_BASE}/agent/v1/interviews/{interview_id}/events").mock(
        side_effect=httpx.ConnectError("down")
    )
    client = make_client(interview_id, max_attempts=1)
    client.enqueue_segment(segment(interview_id))
    with caplog.at_level(logging.DEBUG):
        await client.flush()
        await client.aclose()
    assert SECRET_TEXT not in caplog.text
    assert "failed" in caplog.text
