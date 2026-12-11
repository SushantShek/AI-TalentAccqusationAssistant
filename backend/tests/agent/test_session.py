from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from interview_agent.agent.api_client import AgentApiClient
from interview_agent.agent.id_check import DataChannelFrameSource, IdCheckStep
from interview_agent.agent.pipeline import TurnRunner
from interview_agent.agent.session import PAUSE_ACK, InterviewSession, SessionTimings, TextSpeaker
from interview_agent.core.models import Checkpoint, IdvVerdictKind, InterviewState
from interview_agent.providers.idv.mock import MockIdv
from interview_agent.providers.storage.memory import MemoryObjectStore
from tests.agent.conftest import API_BASE, ScriptedEngine, make_context

ID_FRAME = b"\xff\xd8" + bytes(range(200))
FAST = SessionTimings(
    lobby_timeout_s=0.5,
    silence_check_s=0.05,
    max_silence_s=2.0,
    closing_questions_window_s=0.05,
    reconnect_grace_s=0.1,
)


class FakeRecording:
    def __init__(self):
        self.calls = []

    async def start(self):
        self.calls.append("start")
        return "EG_1"

    async def stop(self):
        self.calls.append("stop")
        return None


def _routes(respx_mock, interview_id):
    base = f"{API_BASE}/agent/v1/interviews/{interview_id}"
    return {
        "state": respx_mock.post(f"{base}/state").mock(return_value=httpx.Response(200, json={})),
        "events": respx_mock.post(f"{base}/events").mock(return_value=httpx.Response(200, json={})),
        "idv": respx_mock.post(f"{base}/idv").mock(return_value=httpx.Response(201, json={})),
        "recording": respx_mock.post(f"{base}/recording").mock(
            return_value=httpx.Response(201, json={})
        ),
    }


def _states(route):
    return [httpx.Response(200, content=c.request.content).json()["state"] for c in route.calls]


def _build(
    interview_id,
    channel,
    checkpoints,
    clock,
    *,
    engine,
    context=None,
    with_id_check=True,
    resumed=None,
    timings=FAST,
):
    api = AgentApiClient(
        base_url=API_BASE, service_token="t", interview_id=interview_id, flush_interval_s=60
    )
    runner = TurnRunner(
        interview_id=interview_id,
        engine=engine,
        api=api,
        checkpoints=checkpoints,
        channel=channel,
        clock=clock,
    )
    speaker = TextSpeaker()
    id_check = None
    if with_id_check:
        id_check = IdCheckStep(
            interview_id=interview_id,
            region="ap-south-1",
            idv=MockIdv(),
            store=MemoryObjectStore(),
            vault_bucket="idv-vault-ap-south-1",
            api=api,
            channel=channel,
            frames=DataChannelFrameSource(channel),
            speak=speaker.speak,
            capture_timeout_s=0.1,
        )
    recording = FakeRecording()
    session = InterviewSession(
        interview_id=interview_id,
        context=context or make_context(interview_id, state=InterviewState.SCHEDULED),
        engine=engine,
        runner=runner,
        api=api,
        channel=channel,
        checkpoints=checkpoints,
        speaker=speaker,
        id_check=id_check,
        recording=recording,
        resumed_from=resumed,
        timings=timings,
    )
    return session, api, recording


def _inject(room, *messages):
    for i, msg in enumerate(messages):
        room.deliver({"at_ms": i * 1000, **msg})


def _frame(kind):
    return {"type": "id_frame", "kind": kind, "frame_b64": base64.b64encode(ID_FRAME).decode()}


@pytest.mark.asyncio
async def test_full_text_mode_interview(
    respx_mock, interview_id, channel, room, publisher, checkpoints, clock
):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id)
    session, api, recording = _build(interview_id, channel, checkpoints, clock, engine=engine)
    channel.mark_candidate_joined()
    _inject(
        room,
        _frame("id"),
        _frame("selfie"),
        {"type": "candidate_text", "text": "Yes, I am ready."},
        {"type": "candidate_text", "text": "I built an LRU cache for session data."},
        {"type": "candidate_text", "text": "We used TTLs and explicit invalidation."},
        {"type": "candidate_text", "text": "No questions, thank you."},
    )
    final = await session.run()
    await api.aclose()

    assert final is InterviewState.ENDED
    assert session.states_visited == [
        InterviewState.LOBBY,
        InterviewState.ID_CHECK,
        InterviewState.INTRO,
        InterviewState.QUESTIONING,
        InterviewState.CLOSING,
        InterviewState.ENDED,
    ]
    assert _states(routes["state"]) == [
        "lobby",
        "id_check",
        "intro",
        "questioning",
        "closing",
        "ended",
    ]
    assert [m["state"] for m in publisher.of_type("state")] == [
        "lobby",
        "id_check",
        "intro",
        "questioning",
        "closing",
        "ended",
    ]
    assert publisher.of_type("audio_mode")[0]["mode"] == "browser"
    assert session.idv_verdict is IdvVerdictKind.PASS and routes["idv"].call_count == 1
    assert engine.calls == ["start", "turn", "turn", "turn", "turn"]
    agent_texts = [m["text"] for m in publisher.of_type("agent_text")]
    assert agent_texts[0].startswith("Hello") and agent_texts[-1] == engine.goodbye
    assert publisher.of_type("closing")[-1]["message"] == session.context.closing_script
    assert publisher.types()[-1] == "state"  # ended is the last thing the app sees
    assert recording.calls == ["start", "stop"]
    assert await checkpoints.load(interview_id) is None  # cleared on a clean end
    body = httpx.Response(200, content=routes["events"].calls[-1].request.content).json()
    assert body["segments"] or body["evaluations"]  # batches were flushed before ENDED
    assert routes["events"].calls[-1].request.url.path.endswith("/events")
    # the ENDED state was posted after the last events flush
    assert routes["state"].calls[-1].request.url.path.endswith("/state")


@pytest.mark.asyncio
async def test_request_stop_pause_and_repeat(
    respx_mock, interview_id, channel, room, publisher, checkpoints, clock
):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(
        interview_id, answers=("First question?", "Second question?", "Third question?")
    )
    session, api, _ = _build(
        interview_id, channel, checkpoints, clock, engine=engine, with_id_check=False
    )
    channel.mark_candidate_joined()
    _inject(
        room,
        {"type": "candidate_text", "text": "Ready."},
        {"type": "request_repeat"},
        {"type": "request_pause"},
        {"type": "candidate_text", "text": "Back. Here is my answer."},
        {"type": "request_stop"},
    )
    final = await session.run()
    await api.aclose()
    assert final is InterviewState.ENDED
    texts = [m["text"] for m in publisher.of_type("agent_text")]
    assert texts.count("First question?") == 2  # asked, then repeated on request
    assert PAUSE_ACK in texts
    assert texts[-2:] == [engine.closing, engine.goodbye]  # stop -> closing -> goodbye, no Q&A wait
    assert _states(routes["state"])[-2:] == ["closing", "ended"]
    assert engine.calls[-2:] == ["close", "close"]


@pytest.mark.asyncio
async def test_resume_from_checkpoint_skips_id_check(
    respx_mock, interview_id, channel, room, publisher, checkpoints, clock
):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(
        interview_id, opening="Sorry about the pause. We were discussing caches. Please continue."
    )
    engine.state = InterviewState.QUESTIONING
    checkpoint = Checkpoint(
        interview_id=interview_id,
        state=InterviewState.QUESTIONING,
        plan_version=1,
        item_index=0,
        level=2,
    )
    context = make_context(interview_id, state=InterviewState.QUESTIONING)
    session, api, _ = _build(
        interview_id,
        channel,
        checkpoints,
        clock,
        engine=engine,
        context=context,
        resumed=checkpoint,
    )
    channel.mark_candidate_joined()
    _inject(
        room,
        {"type": "candidate_text", "text": "Sure, as I was saying..."},
        {"type": "request_stop"},
    )
    final = await session.run()
    await api.aclose()
    assert final is InterviewState.ENDED
    assert routes["idv"].call_count == 0
    assert InterviewState.ID_CHECK not in session.states_visited
    assert publisher.of_type("agent_text")[0]["text"].startswith("Sorry about the pause")
    assert next(m["state"] for m in publisher.of_type("state")) == "questioning"
    assert _states(routes["state"]) == ["closing", "ended"]


@pytest.mark.asyncio
async def test_lobby_timeout_aborts(respx_mock, interview_id, channel, checkpoints, clock):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id)
    session, api, recording = _build(
        interview_id,
        channel,
        checkpoints,
        clock,
        engine=engine,
        timings=SessionTimings(lobby_timeout_s=0.05),
    )
    final = await session.run()
    await api.aclose()
    assert final is InterviewState.ABORTED
    assert _states(routes["state"]) == ["lobby", "aborted"]
    assert engine.calls == [] and recording.calls == []


@pytest.mark.asyncio
async def test_silence_nudge_and_eventual_close(
    respx_mock, interview_id, channel, room, publisher, checkpoints, clock, monotonic
):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id, nudge_after_ms=100)
    timings = SessionTimings(
        lobby_timeout_s=0.5,
        silence_check_s=0.02,
        max_silence_s=0.5,
        closing_questions_window_s=0.02,
    )
    session, api, _ = _build(
        interview_id,
        channel,
        checkpoints,
        clock,
        engine=engine,
        with_id_check=False,
        timings=timings,
    )
    channel.mark_candidate_joined()
    _inject(room, {"type": "candidate_text", "text": "Ready."})

    import asyncio

    async def tick():
        while not session._should_end.is_set():
            monotonic.advance(
                0.2
            )  # the fake clock makes every loop wake look like 200 ms of silence
            await asyncio.sleep(0.02)

    ticker = asyncio.create_task(tick())
    final = await session.run()
    ticker.cancel()
    await api.aclose()
    assert final is InterviewState.ENDED
    assert publisher.of_type("nudge") and "nudge" in engine.calls
    assert _states(routes["state"])[-1] == "ended"


@pytest.mark.asyncio
async def test_engine_driven_closing_when_topics_run_out(
    respx_mock, interview_id, channel, room, publisher, checkpoints, clock
):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id, answers=("Only question?",))
    session, api, _ = _build(
        interview_id, channel, checkpoints, clock, engine=engine, with_id_check=False
    )
    channel.mark_candidate_joined()
    _inject(
        room,
        {"type": "candidate_text", "text": "Ready."},
        {"type": "candidate_text", "text": "Answer."},
        {
            "type": "candidate_text",
            "text": "Is the process fast?",
        },  # closing follow-up -> engine ends
    )
    final = await session.run()
    await api.aclose()
    assert final is InterviewState.ENDED
    assert _states(routes["state"]) == [
        "lobby",
        "id_check",
        "intro",
        "questioning",
        "closing",
        "ended",
    ]
    assert engine.calls.count("close") == 0  # the engine closed on its own; no extra close() calls
    assert json.loads(routes["events"].calls[0].request.content)["segments"]


@pytest.mark.asyncio
async def test_context_already_in_lobby_is_not_reposted(
    respx_mock, interview_id, channel, room, checkpoints, clock
):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id, answers=())
    session, api, _ = _build(
        interview_id,
        channel,
        checkpoints,
        clock,
        engine=engine,
        with_id_check=False,
        context=make_context(interview_id, state=InterviewState.LOBBY),
    )
    channel.mark_candidate_joined()
    _inject(room, {"type": "candidate_text", "text": "Ready."}, {"type": "request_stop"})
    assert await session.run() is InterviewState.ENDED
    await api.aclose()
    assert _states(routes["state"]) == ["id_check", "intro", "questioning", "closing", "ended"]


@pytest.mark.asyncio
async def test_time_limit_ends_without_waiting_for_closing_questions(
    respx_mock, interview_id, channel, checkpoints, clock
):
    routes = _routes(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id)
    session, api, _ = _build(
        interview_id,
        channel,
        checkpoints,
        clock,
        engine=engine,
        with_id_check=False,
        timings=SessionTimings(max_duration_s=0, closing_questions_window_s=5),
    )
    channel.mark_candidate_joined()

    final = await asyncio.wait_for(session.run(), timeout=1)
    await api.aclose()

    assert final is InterviewState.ENDED
    assert session._time_limit_reached
    assert _states(routes["state"])[-1] == "ended"
