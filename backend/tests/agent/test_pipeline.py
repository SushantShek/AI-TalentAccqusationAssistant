from __future__ import annotations

import asyncio

import httpx
import pytest

from interview_agent.agent.api_client import AgentApiClient
from interview_agent.agent.pipeline import (
    FILLER_DEFAULT,
    TurnRunner,
    filler_phrase,
    split_sentences,
)
from interview_agent.core.models import InterviewState, Speaker
from tests.agent.conftest import API_BASE, ScriptedEngine


def _api(respx_mock, interview_id):
    route = respx_mock.post(f"{API_BASE}/agent/v1/interviews/{interview_id}/events").mock(
        return_value=httpx.Response(200, json={})
    )
    return AgentApiClient(
        base_url=API_BASE, service_token="t", interview_id=interview_id, flush_interval_s=60
    ), route


def test_split_sentences_and_filler():
    assert split_sentences("One. Two!  Three? ") == ["One.", "Two!", "Three?"]
    assert isinstance(filler_phrase("en"), str) and filler_phrase("en")
    assert filler_phrase("xx") or FILLER_DEFAULT


@pytest.mark.asyncio
async def test_run_turn_publishes_and_posts(
    respx_mock, interview_id, channel, publisher, checkpoints, clock
):
    api, route = _api(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id)
    turns = []

    async def on_turn(turn):
        turns.append(turn)

    runner = TurnRunner(
        interview_id=interview_id,
        engine=engine,
        api=api,
        checkpoints=checkpoints,
        channel=channel,
        clock=clock,
        on_turn=on_turn,
    )
    spoken = []

    async def speak(text):
        spoken.append(text)
        return True

    segment = runner.candidate_segment("Yes, ready.", end_ms=4000)
    assert (
        segment.speaker is Speaker.CANDIDATE and segment.end_ms == 4000 and segment.start_ms < 4000
    )
    turn = await runner.run_turn(segment, speak)
    assert turn is not None and turn.state is InterviewState.QUESTIONING
    assert spoken == ["Good.", "Tell me about a cache you designed."]
    captions = publisher.of_type("caption")
    assert captions[0]["speaker"] == "candidate" and captions[0]["final"] is True
    agent_captions = [c for c in captions if c["speaker"] == "agent"]
    assert [c["final"] for c in agent_captions] == [False, False, True]
    assert agent_captions[-1]["text"] == "Good. Tell me about a cache you designed."
    assert len({c["segment_id"] for c in agent_captions}) == 1
    assert (
        publisher.of_type("agent_text")[-1]["text"] == "Good. Tell me about a cache you designed."
    )
    assert (await checkpoints.load(interview_id)).state is InterviewState.QUESTIONING
    assert turns == [turn] and runner.last_agent_text == turn.text
    await api.flush()
    body = httpx.Response(200, content=route.calls[0].request.content).json()
    assert [s["speaker"] for s in body["segments"]] == ["candidate", "agent"]
    assert len(body["evaluations"]) == 1 and body["checkpoint"]["state"] == "questioning"
    await api.aclose()


@pytest.mark.asyncio
async def test_filler_once_when_first_sentence_is_slow(
    respx_mock, interview_id, channel, publisher, checkpoints, clock
):
    api, _ = _api(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id, first_sentence_delay_s=0.15)
    runner = TurnRunner(
        interview_id=interview_id,
        engine=engine,
        api=api,
        checkpoints=checkpoints,
        channel=channel,
        clock=clock,
        filler_after_s=0.02,
    )
    spoken = []

    async def speak(text):
        spoken.append(text)
        return True

    await runner.run_turn(runner.candidate_segment("ready"), speak)
    assert spoken[0] == runner.filler and spoken.count(runner.filler) == 1
    assert runner.fillers_spoken == 1
    # the filler is not part of the transcript or captions
    assert runner.filler not in publisher.of_type("agent_text")[-1]["text"]
    await api.aclose()


@pytest.mark.asyncio
async def test_interrupted_turn_marks_segment_and_drains_engine(
    respx_mock, interview_id, channel, publisher, checkpoints, clock
):
    api, route = _api(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id)
    runner = TurnRunner(
        interview_id=interview_id,
        engine=engine,
        api=api,
        checkpoints=checkpoints,
        channel=channel,
        clock=clock,
    )

    async def speak(text):
        return False  # barge-in on the first sentence

    await runner.run_turn(runner.candidate_segment("ready"), speak)
    await runner.wait_background()
    assert runner.turns_completed == 1  # the engine turn was still completed off-path
    await api.flush()
    body = httpx.Response(200, content=route.calls[0].request.content).json()
    agent = next(s for s in body["segments"] if s["speaker"] == "agent")
    assert agent["interrupted"] is True and agent["text"] == "Good."
    await api.aclose()


@pytest.mark.asyncio
async def test_deliver_and_fallback_engine_without_streaming(
    respx_mock, interview_id, channel, checkpoints, clock
):
    api, _ = _api(respx_mock, interview_id)
    engine = ScriptedEngine(interview_id)
    runner = TurnRunner(
        interview_id=interview_id,
        engine=engine,
        api=api,
        checkpoints=checkpoints,
        channel=channel,
        clock=clock,
    )
    spoken = []

    async def speak(text):
        spoken.append(text)
        return True

    opening = await engine.start()
    assert await runner.deliver(opening, speak) is True
    assert spoken == split_sentences(opening.text)
    assert runner.last_turn is opening

    class NoStream:
        def __init__(self, inner):
            self._inner = inner

        async def on_candidate_turn(self, segment):
            return await self._inner.on_candidate_turn(segment)

    runner2 = TurnRunner(
        interview_id=interview_id,
        engine=NoStream(engine),
        api=api,
        checkpoints=checkpoints,
        channel=channel,
        clock=clock,
    )
    turn = await runner2.run_turn(runner2.candidate_segment("ready"), speak)
    assert turn is not None and turn.state is InterviewState.QUESTIONING
    await api.aclose()
    await asyncio.sleep(0)
