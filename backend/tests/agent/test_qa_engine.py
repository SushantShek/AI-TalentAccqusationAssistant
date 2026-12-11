"""The question-bank interview behind the voice pipeline's engine contract."""

from __future__ import annotations

import random
from pathlib import Path
from uuid import uuid4

import pytest

from interview_agent.agent.qa_engine import LiveContext, QABankEngine
from interview_agent.agent.text_mode import SessionClock
from interview_agent.api.schemas import AgentQAContextOut
from interview_agent.core.models import InterviewState, Region, Speaker, TranscriptSegment
from interview_agent.providers.llm.mock import MockLLM

IID = uuid4()
QA = AgentQAContextOut(
    candidate_name="Asha Rao",
    candidate_first_name="Asha",
    resume_text="RAG, MCP and agents in Python.",
    region=Region.AP_SOUTH_1,
    interview_state="intro",
    closing_script="Thanks.",
)


def _engine(tmp_path: Path) -> QABankEngine:
    return QABankEngine(
        interview_id=IID,
        context=QA,
        llm=MockLLM(),
        clock=SessionClock(),
        reports_dir=tmp_path,
        rng=random.Random(5),
    )


def _said(text: str) -> TranscriptSegment:
    return TranscriptSegment(
        interview_id=IID, speaker=Speaker.CANDIDATE, text=text, start_ms=0, end_ms=1
    )


@pytest.mark.asyncio
async def test_start_greets_explains_and_asks_for_the_introduction(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    turn = await engine.start()
    assert turn.text.startswith("Hello Asha, welcome")
    assert "limited to 20 minutes" in turn.text and "brief introduction" in turn.text
    assert not turn.should_end and engine.state is InterviewState.INTRO
    await engine.close()


@pytest.mark.asyncio
async def test_each_answer_moves_on_and_the_interview_ends_with_a_report(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    await engine.start()
    turn = await engine.on_candidate_turn(_said("I am a backend engineer."))
    assert "Question 1 of 5." in turn.text and engine.state is InterviewState.QUESTIONING
    for _ in range(40):
        if turn.should_end:
            break
        turn = await engine.on_candidate_turn(_said("It is a protocol that standardises tools."))
    assert turn.should_end and engine.state is InterviewState.ENDED
    assert engine.result is not None and engine.result.intro == "I am a backend engineer."
    assert engine.report_path is not None and engine.report_path.exists()
    assert "OVERALL SCORE" in engine.report_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_end_interview_mid_way_still_writes_the_report(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    await engine.start()
    await engine.on_candidate_turn(_said("Hello, I am Asha."))
    turn = await engine.close()
    assert turn.should_end and engine.state is InterviewState.ENDED
    assert engine.result is not None and engine.result.candidate_left
    assert engine.report_path is not None and engine.report_path.exists()


def test_live_context_maps_the_qa_context() -> None:
    ctx = LiveContext.from_qa(QA)
    assert ctx.interview.state is InterviewState.INTRO and ctx.closing_script == "Thanks."
