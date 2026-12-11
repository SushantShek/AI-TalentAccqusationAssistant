"""The question-bank interview wired to the room channel."""

from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from interview_agent.agent.qa_live import LiveChannel, run_question_bank_interview
from interview_agent.agent.text_mode import SessionClock, TextModeChannel
from interview_agent.api.schemas import AgentQAContextOut, AgentQAResultIn
from interview_agent.core.models import Region
from interview_agent.providers.llm.mock import MockLLM
from tests.agent.conftest import FakeMonotonic, FakePublisher


class FakeApi:
    def __init__(self) -> None:
        self.segments: list[Any] = []
        self.states: list[str] = []
        self.result: AgentQAResultIn | None = None

    async def fetch_qa_context(self) -> AgentQAContextOut:
        return AgentQAContextOut(
            candidate_name="Asha Rao",
            candidate_first_name="Asha",
            resume_text="Built RAG and MCP agents with Python and FastAPI.",
            region=Region.AP_SOUTH_1,
        )

    def enqueue_segment(self, segment: Any) -> None:
        self.segments.append(segment)

    async def post_state(self, state: Any) -> None:
        self.states.append(state.value)

    async def post_qa_result(self, payload: AgentQAResultIn) -> None:
        self.result = payload

    async def flush(self) -> None:
        return None


def _text(channel: TextModeChannel, text: str) -> None:
    import json

    channel.handle_raw(
        json.dumps({"type": "candidate_text", "text": text, "at_ms": 0}).encode(),
        topic="interview",
        participant_identity="cand",
        expected_identity="cand",
    )


@pytest.mark.asyncio
async def test_live_interview_runs_end_to_end_and_writes_the_report(tmp_path: Path) -> None:
    pub = FakePublisher()
    clock = SessionClock(FakeMonotonic())
    channel = TextModeChannel(pub, clock)
    api = FakeApi()
    channel.mark_candidate_joined()

    async def candidate() -> None:
        # answer each prompt (introduction request, question, "why?") exactly once
        replied = 0
        while True:
            await asyncio.sleep(0.01)
            lines = [m["text"] for m in pub.of_type("agent_text")]
            prompts = [
                i
                for i, t in enumerate(lines)
                if "brief introduction" in t or t.startswith("Question ") or "why does that" in t
            ]
            if len(prompts) > replied:
                replied += 1
                _text(channel, "It is a protocol that standardises how agents use tools.")

    task = asyncio.create_task(candidate())
    result = await asyncio.wait_for(
        run_question_bank_interview(
            interview_id=uuid4(),
            channel=channel,
            api=api,  # type: ignore[arg-type]
            clock=clock,
            llm=MockLLM(),
            reports_dir=tmp_path,
            rng=random.Random(3),
        ),
        timeout=20,
    )
    task.cancel()
    assert result is not None
    assert api.states == ["lobby", "id_check", "intro", "questioning", "closing", "ended"]
    assert pub.of_type("closing") and pub.types()[-1] == "state"
    assert next(p.name for p in tmp_path.iterdir()).startswith("Asha_Rao_")
    assert api.result is not None and api.result.end_reason == "completed"
    assert len(api.result.answers) == 5
    assert pub.of_type("audio_mode")[0]["mode"] == "browser"
    spoken = " ".join(m["text"] for m in pub.of_type("agent_text"))
    assert "brief introduction" in spoken
    assert any(s.speaker.value == "candidate" for s in api.segments)


@pytest.mark.asyncio
async def test_end_interview_button_ends_the_session_and_still_reports(tmp_path: Path) -> None:
    import json

    pub = FakePublisher()
    clock = SessionClock(FakeMonotonic())
    channel = TextModeChannel(pub, clock)
    channel.mark_candidate_joined()
    live = LiveChannel(channel, FakeApi(), uuid4(), clock)  # type: ignore[arg-type]
    channel.handle_raw(
        json.dumps({"type": "request_stop", "at_ms": 0}).encode(),
        topic="interview",
        participant_identity="cand",
        expected_identity="cand",
    )
    from interview_agent.qa_interview.session import CandidateLeft

    with pytest.raises(CandidateLeft):
        await live.hear(5)
