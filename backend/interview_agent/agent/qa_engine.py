"""The question-bank interview as an engine the voice pipeline can drive.

``QAInterview`` pulls: it awaits the candidate's next answer. The room pushes: each candidate
turn arrives as a call. This adapter runs the interview as a background task and hands each
turn's spoken lines back to the caller, so ``InterviewSession`` and the LiveKit voice pipeline
(speech-to-text in, text-to-speech out) work unchanged. The interviewer's wording is fixed text;
a model only grades answers.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from interview_agent.agent.pipeline import split_sentences
from interview_agent.agent.qa_live import CLOSING_MESSAGE, TIME_LIMIT_S, build_grader
from interview_agent.agent.text_mode import SessionClock
from interview_agent.api.schemas import AgentQAAnswerIn, AgentQAContextOut, AgentQAResultIn
from interview_agent.core.interfaces import AgentTurn
from interview_agent.core.models import Checkpoint, InterviewState, Region, TranscriptSegment
from interview_agent.qa_interview.bank import DEFAULT_BANK, load_bank, select_questions
from interview_agent.qa_interview.report import DEFAULT_REPORTS_DIR, write_report
from interview_agent.qa_interview.session import CandidateLeft, InterviewResult, QAInterview

log = logging.getLogger(__name__)


@dataclass
class _Interview:
    state: InterviewState


@dataclass
class LiveContext:
    """The few context fields ``InterviewSession`` and the agent entry point read."""

    interview: _Interview
    closing_script: str
    language: str
    region: Region
    candidate_first_name: str
    idv_attempts: int = 0

    @classmethod
    def from_qa(cls, qa: AgentQAContextOut) -> LiveContext:
        try:
            state = InterviewState(qa.interview_state)
        except ValueError:
            state = InterviewState.SCHEDULED
        return cls(
            interview=_Interview(state=state),
            closing_script=qa.closing_script or CLOSING_MESSAGE,
            language=qa.language,
            region=qa.region,
            candidate_first_name=qa.candidate_first_name,
            idv_attempts=qa.idv_attempts,
        )


class _Bridge:
    """The ``Channel`` the interview talks to: lines out to an outbox, answers in from a queue."""

    def __init__(self) -> None:
        self.outbox: list[str] = []
        self.inbox: asyncio.Queue[str | None] = asyncio.Queue()
        self.waiting = asyncio.Event()

    async def say(self, text: str) -> None:
        self.outbox.append(text)

    async def hear(self, timeout_s: float) -> str | None:
        self.waiting.set()
        try:
            item = await asyncio.wait_for(self.inbox.get(), timeout_s)
        except TimeoutError:
            return None
        if item is None:
            raise CandidateLeft
        return item

    def feed(self, item: str | None) -> None:
        self.waiting.clear()
        self.inbox.put_nowait(item)

    def take(self) -> list[str]:
        lines, self.outbox = self.outbox, []
        return lines


class QABankEngine:
    def __init__(
        self,
        *,
        interview_id: UUID,
        context: AgentQAContextOut,
        api: Any | None = None,
        llm: Any,
        clock: SessionClock,
        reports_dir: Path | None = None,
        rng: random.Random | None = None,
        time_limit_s: float = TIME_LIMIT_S,
    ) -> None:
        self.interview_id = interview_id
        self._api = api
        self._clock = clock
        self._reports_dir = reports_dir or DEFAULT_REPORTS_DIR
        self._bridge = _Bridge()
        questions = select_questions(
            load_bank(DEFAULT_BANK),
            context.resume_text,
            count=5,
            screening=2,
            rng=rng or random.Random(),
        )
        self._interview = QAInterview(
            candidate=context.candidate_name,
            greet_as=context.candidate_first_name,
            questions=questions,
            channel=self._bridge,
            grader=build_grader(llm),
            time_limit_s=time_limit_s,
            ask_intro=True,
        )
        self._task: asyncio.Task[InterviewResult] | None = None
        self._state = InterviewState.INTRO
        self.last_turn: AgentTurn | None = None
        self.result: InterviewResult | None = None
        self.report_path: Path | None = None

    # ---- engine contract ------------------------------------------------------------------

    @property
    def state(self) -> InterviewState:
        return self._state

    @property
    def checkpoint(self) -> Checkpoint:
        return Checkpoint(
            interview_id=self.interview_id,
            state=self._state,
            plan_version=0,
            elapsed_ms=self._clock.now_ms(),
        )

    async def start(self) -> AgentTurn:
        self._task = asyncio.create_task(self._run(), name="qa-interview")
        await self._idle()
        return self._turn(self._bridge.take())

    async def on_candidate_turn(self, segment: TranscriptSegment) -> AgentTurn:
        async for _ in self.stream_candidate_turn(segment):
            pass
        assert self.last_turn is not None
        return self.last_turn

    async def stream_candidate_turn(self, segment: TranscriptSegment) -> AsyncIterator[str]:
        if self._state is InterviewState.INTRO:
            self._state = InterviewState.QUESTIONING
        self._bridge.feed(segment.text)
        await self._idle()
        turn = self._turn(self._bridge.take())
        for sentence in split_sentences(turn.text):
            yield sentence

    async def on_silence(self, elapsed_ms: int) -> AgentTurn | None:
        """Lines the interview produced on its own: a patience nudge or the time warning."""
        if not self._bridge.outbox:
            return None
        return self._turn(self._bridge.take())

    async def close(self) -> AgentTurn:
        """The session is ending (End interview, silence, drop): finish, report, say goodbye."""
        if self._task is not None and not self._task.done():
            self._bridge.feed(None)  # the interview treats this as the candidate leaving
            await self._idle()
        lines = self._bridge.take()
        return self._turn(lines or [CLOSING_MESSAGE], force_end=True)

    # ---- internals ------------------------------------------------------------------------

    async def _run(self) -> InterviewResult:
        result = await self._interview.run()
        self.result = result
        self.report_path = write_report(result, self._reports_dir)
        if self._api is not None:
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
                report_path=str(self.report_path),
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
                await self._api.post_qa_result(payload)
            except Exception as exc:
                log.warning(
                    "interview %s QA result could not be saved: %s",
                    self.interview_id,
                    type(exc).__name__,
                )
        log.info(
            "interview %s finished: score %s/10, report %s",
            self.interview_id,
            result.score_out_of_10,
            self.report_path,
        )
        return result

    async def _idle(self) -> None:
        """Wait until the interview is waiting for the candidate again, or is over."""
        task = self._task
        assert task is not None
        while not task.done() and not self._bridge.waiting.is_set():
            waiter = asyncio.ensure_future(self._bridge.waiting.wait())
            try:
                await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                waiter.cancel()
        if task.done():
            task.result()  # surface a crash instead of going quiet

    def _turn(self, lines: list[str], *, force_end: bool = False) -> AgentTurn:
        ended = force_end or (self._task is not None and self._task.done())
        if ended:
            self._state = InterviewState.ENDED
        turn = AgentTurn(
            text=" ".join(lines),
            state=self._state,
            checkpoint=self.checkpoint,
            should_end=ended,
        )
        self.last_turn = turn
        return turn
