from __future__ import annotations

import httpx
import pytest

from interview_agent.agent.api_client import AgentApiClient
from interview_agent.agent.recording import EgressResult, RecordingController, http_url
from interview_agent.config import Settings
from tests.agent.conftest import API_BASE


class FakeBackend:
    def __init__(self, *, fail_start=False):
        self.fail_start = fail_start
        self.specs = []
        self.stopped = []
        self.closed = False

    async def start(self, spec):
        self.specs.append(spec)
        if self.fail_start:
            raise ConnectionError("no egress")
        return "EG_123"

    async def stop(self, egress_id):
        self.stopped.append(egress_id)
        return EgressResult(
            egress_id=egress_id, filename="interviews/x/recording.mp4", duration_ms=65_000, size=10
        )

    async def aclose(self):
        self.closed = True


def test_http_url():
    assert http_url("ws://localhost:7880") == "http://localhost:7880"
    assert http_url("wss://lk.example.com") == "https://lk.example.com"


@pytest.mark.asyncio
async def test_recording_start_stop_posts(respx_mock, interview_id, clock, monotonic, monkeypatch):
    monkeypatch.setenv("EGRESS_S3_ENDPOINT_URL", "http://minio:9000")
    route = respx_mock.post(f"{API_BASE}/agent/v1/interviews/{interview_id}/recording").mock(
        return_value=httpx.Response(201, json={})
    )
    api = AgentApiClient(
        base_url=API_BASE, service_token="t", interview_id=interview_id, flush_interval_s=60
    )
    settings = Settings(_env_file=None)
    backend = FakeBackend()
    rec = RecordingController(
        interview_id=interview_id,
        room_name=f"interview-{interview_id}",
        region="eu-central-1",
        settings=settings,
        api=api,
        clock=clock,
        backend=backend,
    )
    assert await rec.start() == "EG_123"
    spec = backend.specs[0]
    assert spec.bucket == "recordings-eu-central-1" and spec.s3_endpoint == "http://minio:9000"
    assert (
        spec.object_key == f"interviews/{interview_id}/recording.mp4" and spec.layout == "speaker"
    )
    monotonic.advance(10)
    payload = await rec.stop()
    assert payload is not None and payload.egress_id == "EG_123" and payload.duration_ms == 65_000
    assert payload.object_key == "interviews/x/recording.mp4" and backend.closed
    body = httpx.Response(200, content=route.calls[0].request.content).json()
    assert body["bucket"] == "recordings-eu-central-1" and body["egress_id"] == "EG_123"
    await api.aclose()


@pytest.mark.asyncio
async def test_recording_unavailable_is_not_fatal(respx_mock, interview_id, clock):
    route = respx_mock.post(f"{API_BASE}/agent/v1/interviews/{interview_id}/recording").mock(
        return_value=httpx.Response(201, json={})
    )
    api = AgentApiClient(
        base_url=API_BASE, service_token="t", interview_id=interview_id, flush_interval_s=60
    )
    rec = RecordingController(
        interview_id=interview_id,
        room_name="r",
        region="ap-south-1",
        settings=Settings(_env_file=None),
        api=api,
        clock=clock,
        backend=FakeBackend(fail_start=True),
    )
    assert await rec.start() is None
    assert await rec.stop() is None
    assert route.call_count == 0
    await api.aclose()
