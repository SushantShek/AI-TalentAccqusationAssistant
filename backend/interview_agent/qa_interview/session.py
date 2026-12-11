"""The interview flow: ask, follow up with "why?", stay patient, stop at the time limit.

Everything said to the candidate is fixed text defined here. The grader's output and the
reference answers never reach the candidate, and no model-generated wording is spoken, so
the interviewer cannot hint at, confirm or correct an answer.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol

from interview_agent.qa_interview.bank import BankQuestion
from interview_agent.qa_interview.grader import AnswerEval, AnswerGrader

TIME_LIMIT_S = 20 * 60
MIN_TO_START_S = 45  # do not begin a new question with less than this left
NUDGE_AFTER_S = 60  # silence before a gentle "take your time"
WARN_AT_S = 120  # one heads-up when this much time remains
MIN_QUESTION_BUDGET_S = 90
BUDGET_FACTOR = 1.5  # patience: wait up to 1.5x the even share of remaining time

REPEAT = re.compile(
    r"\b(repeat|say (that|it) again|come again|pardon|didn'?t (hear|catch)|"
    r"could you (say|ask) (that|it) again)\b",
    re.IGNORECASE,
)
WAIT = re.compile(
    r"\b(give me a (moment|minute|second)|one (moment|moment please|second|minute)|"
    r"let me think|hold on|just a (moment|second|minute))\b",
    re.IGNORECASE,
)

FOLLOW_UP = "Thank you. And why does that matter?"
NUDGE = "Take your time. I am still here whenever you are ready."
PATIENT = "Of course, take your time."
ACKS = ("Thank you.", "Understood.", "Thank you, noted.", "Alright.", "Okay, thank you.")


class CandidateLeft(Exception):
    """Raised by a channel when the candidate disconnects or closes the input."""


Status = Literal["answered", "declined", "timed_out", "not_reached"]


class Channel(Protocol):
    async def say(self, text: str) -> None: ...

    async def hear(self, timeout_s: float) -> str | None:
        """The candidate's next message, or None if nothing arrived within ``timeout_s``."""
        ...


@dataclass
class QuestionResult:
    question: BankQuestion
    status: Status = "not_reached"
    answer: str = ""
    why_answer: str = ""
    asked_why: bool = False
    definition_score: float = 0.0
    why_score: float = 0.0
    notes: str = ""

    @property
    def score(self) -> float:
        """0-2 per question.

        Concept: definition (0-1) plus why (0-1). Screening: good-answer match (0-1) plus
        red-flag freedom (0-1); when the guide lists no red flags for that question, the
        good-answer match is scaled to 0-2 instead.
        """
        if self.question.kind == "screening" and not self.question.red_flags:
            return self.definition_score * 2
        return self.definition_score + self.why_score

    @property
    def red_flag(self) -> bool:
        """A screening question whose listed red flag clearly applied (or was declined)."""
        q = self.question
        if q.kind != "screening" or not q.red_flags:
            return False
        if self.status not in ("answered", "declined"):
            return False  # no answer to judge (time ran out)
        return self.why_score == 0.0


@dataclass
class InterviewResult:
    candidate: str
    started_at: datetime
    ended_at: datetime
    duration_s: float
    time_limit_s: float
    ended_by_time_limit: bool
    candidate_left: bool
    results: list[QuestionResult]
    transcript: list[tuple[float, str, str]] = field(default_factory=list)  # (t_s, who, text)
    intro: str = ""  # the candidate's own introduction; recorded, never scored

    @property
    def score_out_of_10(self) -> float:
        planned = len(self.results)
        if not planned:
            return 0.0
        return round(sum(r.score for r in self.results) / (2 * planned) * 10, 1)


class QAInterview:
    def __init__(
        self,
        *,
        candidate: str,
        questions: list[BankQuestion],
        channel: Channel,
        grader: AnswerGrader,
        time_limit_s: float = TIME_LIMIT_S,
        clock: Callable[[], float] = time.monotonic,
        ask_intro: bool = False,
        greet_as: str | None = None,
    ) -> None:
        self._ask_intro = ask_intro
        self._greet_as = greet_as or candidate
        self._candidate = candidate
        self._questions = questions
        self._ch = channel
        self._grader = grader
        self._limit = time_limit_s
        self._clock = clock
        self._t0 = 0.0
        self._transcript: list[tuple[float, str, str]] = []
        self._warned = False
        self._ack = 0

    # ---- helpers ----------------------------------------------------------------------
    def _remaining(self) -> float:
        return self._t0 + self._limit - self._clock()

    async def _say(self, text: str) -> None:
        self._transcript.append((self._clock() - self._t0, "interviewer", text))
        await self._ch.say(text)

    async def _collect(self, prompt: str, give_up_at: float) -> str | None:
        """Wait patiently for an answer; repeat or pause on request; None if time is up."""
        while True:
            now = self._clock()
            hard = self._t0 + self._limit
            wait = min(hard, give_up_at) - now
            if wait <= 0:
                return None
            if not self._warned and 0 < self._remaining() <= WARN_AT_S:
                self._warned = True
                await self._say("Just so you know, about two minutes remain.")
            text = await self._ch.hear(min(wait, NUDGE_AFTER_S))
            if text is None:
                if min(hard, give_up_at) - self._clock() > 0:
                    await self._say(NUDGE)
                continue
            text = text.strip()
            if not text:
                continue
            self._transcript.append((self._clock() - self._t0, "candidate", text))
            short = len(text.split()) <= 10
            if short and REPEAT.search(text):
                await self._say(prompt)  # verbatim, nothing added
                continue
            if short and WAIT.search(text):
                await self._say(PATIENT)
                continue
            return text

    def _budget(self, questions_left: int) -> float:
        share = self._remaining() / max(1, questions_left)
        return max(MIN_QUESTION_BUDGET_S, share * BUDGET_FACTOR)

    # ---- flow -------------------------------------------------------------------------
    async def run(self) -> InterviewResult:
        started_at = datetime.now(UTC)
        self._t0 = self._clock()
        n = len(self._questions)
        results = [QuestionResult(question=q) for q in self._questions]
        intro = ""
        ended_by_limit = False
        left = False
        try:
            if self._ask_intro:
                intro = await self._opening(n)
            else:
                await self._say(
                    f"Hello {self._greet_as}, thank you for joining. I am an AI interviewer. "
                    f"I will ask you {n} questions, and the conversation is limited to "
                    f"{int(self._limit // 60)} minutes. Please take as much time as you need on "
                    "each answer. I will not comment on your answers during the interview."
                )
        except CandidateLeft:
            left = True
        try:
            if left:
                raise CandidateLeft
            for i, res in enumerate(results):
                if self._remaining() < MIN_TO_START_S:
                    ended_by_limit = True
                    break
                if await self._ask(i, n, res):
                    ended_by_limit = True
                    break
        except CandidateLeft:
            left = True
        if not left and any(r.status in ("not_reached", "timed_out") for r in results):
            ended_by_limit = True
        closing = "Thank you for your time. That brings us to the end of the interview. "
        if ended_by_limit:
            closing = "We have reached the time limit for this interview. Thank you for your time. "
        if not left:
            await self._say(closing + "The team will be in touch about next steps.")
        return InterviewResult(
            candidate=self._candidate,
            started_at=started_at,
            ended_at=datetime.now(UTC),
            duration_s=self._clock() - self._t0,
            time_limit_s=self._limit,
            ended_by_time_limit=ended_by_limit,
            candidate_left=left,
            results=results,
            transcript=self._transcript,
            intro=intro,
        )

    async def _opening(self, n: int) -> str:
        """Greet, explain the process, then ask for a brief introduction (recorded, not scored)."""
        minutes = int(self._limit // 60)
        await self._say(
            f"Hello {self._greet_as}, welcome, and thank you for joining. I am an AI interviewer."
        )
        await self._say(
            "Here is how this will work. First I will ask you for a short introduction. Then I "
            f"will ask you {n} questions about your experience and technical knowledge. For some "
            "of them I will follow up and ask why. The whole conversation is limited to "
            f"{minutes} minutes, but please take as much time as you need on each answer. I "
            "will not give hints or comment on your answers, and you can ask me to repeat a "
            "question at any time."
        )
        prompt = "To begin, please give me a brief introduction about yourself and your background."
        await self._say(prompt)
        give_up = self._clock() + min(180.0, max(60.0, self._remaining() / 4))
        intro = await self._collect(prompt, give_up)
        if intro is not None:
            await self._say("Thank you. Let us start with the questions.")
        return intro or ""

    async def _ask(self, index: int, total: int, res: QuestionResult) -> bool:
        """Run one question. Returns True when the overall time limit ended it."""
        q = res.question
        prompt = f"Question {index + 1} of {total}. {q.question}"
        await self._say(prompt)
        give_up = self._clock() + self._budget(total - index)
        answer = await self._collect(prompt, give_up)
        if answer is None:
            res.status = "timed_out" if self._remaining() <= 0 else "declined"
            res.notes = "No answer given within the time available."
            if res.status == "declined":
                await self._say("Let us move on to the next question.")
            return res.status == "timed_out"
        res.answer = answer
        first = await self._grader.grade(q, answer)
        final = first
        if q.kind == "concept" and not first.non_answer and first.why_score < 1.0:
            res.asked_why = True
            await self._say(FOLLOW_UP)
            why = await self._collect(FOLLOW_UP, self._clock() + self._budget(total - index))
            if why is not None:
                res.why_answer = why
                second = await self._grader.grade(q, f"{answer}\n{why}")
                final = AnswerEval(
                    definition_score=max(first.definition_score, second.definition_score),
                    why_score=max(first.why_score, second.why_score),
                    non_answer=second.non_answer and first.non_answer,
                    notes=second.notes or first.notes,
                )
        res.definition_score, res.why_score, res.notes = (
            final.definition_score,
            final.why_score,
            final.notes,
        )
        res.status = "declined" if final.non_answer else "answered"
        await self._say(ACKS[self._ack % len(ACKS)])
        self._ack += 1
        return self._remaining() <= 0
