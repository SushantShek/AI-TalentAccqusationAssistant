"""Question-bank interview in the live room (text mode).

Flow: greet, explain the process, ask for a brief introduction, ask the questions drawn from the
question bank (screening first, then concept, with a "why?" follow-up), end when the questions
are done, the time limit passes, or the candidate ends it, then write the scored report.

The interviewer text is fixed (no hints). A model only grades answers, after the fact.
"""

from __future__ import annotations

import asyncio
import logging
import random
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from interview_agent.agent.api_client import AgentApiClient
from interview_agent.agent.text_mode import CandidateMessage, SessionClock, TextModeChannel
from interview_agent.api.schemas import AgentQAAnswerIn, AgentQAResultIn
from interview_agent.core.models import InterviewState, Speaker, TranscriptSegment
from interview_agent.qa_interview.bank import DEFAULT_BANK, load_bank, select_questions
from interview_agent.qa_interview.grader import AnswerGrader, KeywordGrader, LLMAnswerGrader
from interview_agent.qa_interview.report import DEFAULT_REPORTS_DIR, write_report
from interview_agent.qa_interview.session import CandidateLeft, InterviewResult, QAInterview

log = logging.getLogger(__name__)

TIME_LIMIT_S = 20 * 60
REJOIN_GRACE_S = 120.0
# Candidate buttons map onto phrases the interview already understands.
CLOSING_MESSAGE = "Thank you for your time. The team will review your interview and be in touch."
REPEAT_TEXT = "Could you repeat that?"
PAUSE_TEXT = "Give me a moment please."


class LiveChannel:
    """Adapts the room's :class:`TextModeChannel` to the interview's ``Channel`` protocol and
    records every line as a transcript segment."""

    def __init__(
        self, channel: TextModeChannel, api: AgentApiClient, interview_id: UUID, clock: SessionClock
    ) -> None:
        self._ch = channel
        self._api = api
        self._interview_id = interview_id
        self._clock = clock

    async def say(self, text: str) -> None:
        start = self._clock.now_ms()
        seg_id = uuid4()
        self._api.enqueue_segment(
            TranscriptSegment(
                interview_id=self._interview_id,
                speaker=Speaker.AGENT,
                text=text,
                start_ms=start,
                end_ms=start,
            )
        )
        await self._ch.send_caption(speaker=Speaker.AGENT, text=text, final=True, segment_id=seg_id)
        await self._ch.send_agent_text(text)

    async def hear(self, timeout_s: float) -> str | None:
        loop_end = self._clock.now_ms() + int(timeout_s * 1000)
        while True:
            remaining = (loop_end - self._clock.now_ms()) / 1000
            if remaining <= 0:
                return None
            message = await self._ch.next_message(timeout=remaining)
            if message is None:
                if self._ch.candidate_left.is_set() and not await self._rejoined():
                    raise CandidateLeft
                continue
            text = await self._text_of(message)
            if text is not None:
                return text

    async def _rejoined(self) -> bool:
        self._ch.candidate_joined.clear()
        try:
            await asyncio.wait_for(self._ch.candidate_joined.wait(), REJOIN_GRACE_S)
        except TimeoutError:
            return False
        self._ch.candidate_left.clear()
        return True

    async def _text_of(self, message: CandidateMessage) -> str | None:
        if message.type == "request_stop":
            raise CandidateLeft
        if message.type == "request_repeat":
            return REPEAT_TEXT
        if message.type == "request_pause":
            return PAUSE_TEXT
        if message.type != "candidate_text" or not message.text.strip():
            return None
        end = self._clock.now_ms()
        segment = TranscriptSegment(
            interview_id=self._interview_id,
            speaker=Speaker.CANDIDATE,
            text=message.text,
            start_ms=max(0, end - max(500, len(message.text) * 60)),
            end_ms=end,
        )
        self._api.enqueue_segment(segment)
        await self._ch.send_caption(
            speaker=Speaker.CANDIDATE, text=message.text, final=True, segment_id=segment.id
        )
        return message.text


def build_grader(llm: Any) -> AnswerGrader:
    return KeywordGrader() if getattr(llm, "name", "mock") == "mock" else LLMAnswerGrader(llm)


async def run_question_bank_interview(
    *,
    interview_id: UUID,
    channel: TextModeChannel,
    api: AgentApiClient,
    clock: SessionClock,
    llm: Any,
    reports_dir: Path | None = None,
    rng: random.Random | None = None,
    time_limit_s: float = TIME_LIMIT_S,
) -> InterviewResult | None:
    """Run the whole interview. Returns None if the candidate never joined."""
    context = await api.fetch_qa_context()

    async def enter(state: InterviewState) -> None:
        await channel.send_state(state)
        try:
            await api.post_state(state)
        except Exception as exc:  # the API may be briefly down; the interview continues
            log.warning("posting state %s failed: %s", state.value, type(exc).__name__)

    await enter(InterviewState.LOBBY)
    try:
        await asyncio.wait_for(channel.candidate_joined.wait(), 600.0)
    except TimeoutError:
        log.info("interview %s: candidate did not join; aborting", interview_id)
        await enter(InterviewState.ABORTED)
        return None

    await channel.send_audio_mode("browser")
    clock.start()
    await enter(InterviewState.ID_CHECK)  # the state machine requires the step; no check is run
    await enter(InterviewState.INTRO)
    bank = load_bank(DEFAULT_BANK)
    questions = select_questions(
        bank, context.resume_text, count=5, screening=2, rng=rng or random.Random()
    )
    interview = QAInterview(
        candidate=context.candidate_name,
        greet_as=context.candidate_first_name,
        questions=questions,
        channel=LiveChannel(channel, api, interview_id, clock),
        grader=build_grader(llm),
        time_limit_s=time_limit_s,
        ask_intro=True,
    )
    await enter(InterviewState.QUESTIONING)
    result = await interview.run()
    await enter(InterviewState.CLOSING)
    await channel.send_closing(CLOSING_MESSAGE)
    path = write_report(result, reports_dir or DEFAULT_REPORTS_DIR)
    payload = AgentQAResultIn(
        candidate_name=result.candidate,
        started_at=result.started_at,
        ended_at=result.ended_at,
        end_reason=(
            "candidate_left"
            if result.candidate_left
            else "time_limit"
            if result.ended_by_time_limit
            else "completed"
        ),
        score_out_of_10=result.score_out_of_10,
        report_path=str(path),
        answers=[
            AgentQAAnswerIn(
                position=index,
                question_id=answer.question.id,
                question_text=answer.question.question,
                kind=answer.question.kind,
                answer_text="\n\nWhy: ".join(
                    part for part in (answer.answer, answer.why_answer) if part
                ),
                definition_score=answer.definition_score,
                why_score=answer.why_score,
                score=answer.score,
                red_flag=answer.red_flag,
                notes=answer.notes or None,
            )
            for index, answer in enumerate(result.results, start=1)
        ],
    )
    try:
        await api.post_qa_result(payload)
    except Exception as exc:
        log.warning(
            "interview %s QA result could not be saved: %s", interview_id, type(exc).__name__
        )
    await api.flush()
    log.info(
        "interview %s finished: score %s/10, report %s",
        interview_id,
        result.score_out_of_10,
        path,
    )
    await enter(InterviewState.ENDED)
    return result
