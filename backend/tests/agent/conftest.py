"""Fixtures for the voice-agent tests: scripted engine, fake room/publisher, fake clock."""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from interview_agent.agent.redis_checkpoint import MemoryCheckpointStore
from interview_agent.agent.text_mode import TOPIC, SessionClock, TextModeChannel, room_name
from interview_agent.api.schemas import AgentContextOut
from interview_agent.core.interfaces import AgentTurn
from interview_agent.core.levels import ExperienceBand, LadderAction
from interview_agent.core.models import (
    Checkpoint,
    Interview,
    InterviewPlan,
    InterviewState,
    Ladder,
    PlanItem,
    Region,
    TopicOrigin,
    TranscriptSegment,
    TurnEvaluation,
)

API_BASE = "http://api.test"
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def split(text: str) -> list[str]:
    return [s for s in _SENTENCE.split(text.strip()) if s]


class FakeMonotonic:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakePublisher:
    """Records every agent -> candidate message as decoded JSON."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.fail = False

    async def publish_data(self, payload: bytes, *, topic: str, reliable: bool = True) -> None:
        assert topic == TOPIC
        assert reliable is True
        if self.fail:
            raise RuntimeError("publish failed")
        self.messages.append(json.loads(payload.decode("utf-8")))

    def of_type(self, type_: str) -> list[dict[str, Any]]:
        return [m for m in self.messages if m["type"] == type_]

    def types(self) -> list[str]:
        return [m["type"] for m in self.messages]


class FakeRoom:
    """Just enough of a room for the channel tests: deliver candidate packets."""

    def __init__(self, channel: TextModeChannel, candidate: str) -> None:
        self.channel = channel
        self.candidate = candidate

    def deliver(self, message: dict[str, Any], *, identity: str | None = None, topic: str = TOPIC):
        return self.channel.handle_raw(
            json.dumps(message).encode("utf-8"),
            topic=topic,
            participant_identity=identity or self.candidate,
            expected_identity=self.candidate,
        )


class ScriptedEngine:
    """A LiveEngine fake: scripted opening, answers, closing and goodbye."""

    def __init__(
        self,
        interview_id: UUID,
        *,
        opening: str = "Hello, and welcome. This call is recorded. Shall we begin?",
        answers: Iterable[str] = (
            "Good. Tell me about a cache you designed.",
            "Interesting. How did you handle invalidation?",
        ),
        closing: str = "Thank you, that brings us to the end. Any questions about the process?",
        goodbye: str = "Goodbye, and good luck.",
        first_sentence_delay_s: float = 0.0,
        nudge_after_ms: int = 8_000,
    ) -> None:
        self.interview_id = interview_id
        self.state = InterviewState.INTRO
        self.opening = opening
        self._answers = deque(answers)
        self.closing = closing
        self.goodbye = goodbye
        self.delay = first_sentence_delay_s
        self.nudge_after_ms = nudge_after_ms
        self.received: list[TranscriptSegment] = []
        self.calls: list[str] = []
        self.last_turn: AgentTurn | None = None
        self._nudged = False

    @property
    def checkpoint(self) -> Checkpoint:
        return Checkpoint(
            interview_id=self.interview_id,
            state=self.state,
            plan_version=1,
            elapsed_ms=len(self.received) * 1000,
        )

    def _turn(self, text: str, **kw: Any) -> AgentTurn:
        return AgentTurn(text=text, state=self.state, checkpoint=self.checkpoint, **kw)

    async def start(self) -> AgentTurn:
        self.calls.append("start")
        return self._turn(self.opening)

    async def stream_candidate_turn(self, segment: TranscriptSegment):
        self.calls.append("turn")
        self.received.append(segment)
        self.last_turn = None
        if self.state is InterviewState.INTRO:
            self.state = InterviewState.QUESTIONING
        if self.state is InterviewState.CLOSING:
            self.state = InterviewState.ENDED
            for sentence in split(self.goodbye):
                yield sentence
            self.last_turn = self._turn(self.goodbye, should_end=True)
            return
        evaluations: list[TurnEvaluation] = []
        if self._answers:
            text = self._answers.popleft()
            evaluations.append(
                TurnEvaluation(
                    interview_id=self.interview_id,
                    segment_id=segment.id,
                    topic_id=uuid4(),
                    ladder_id=uuid4(),
                    level=1,
                    correctness=0.7,
                    depth=0.6,
                    specificity=0.5,
                    action=LadderAction.HOLD,
                )
            )
        else:
            self.state = InterviewState.CLOSING
            text = self.closing
        for i, sentence in enumerate(split(text)):
            if i == 0 and self.delay:
                await asyncio.sleep(self.delay)
            yield sentence
        self.last_turn = self._turn(text, evaluations=evaluations)

    async def on_candidate_turn(self, segment: TranscriptSegment) -> AgentTurn:
        async for _ in self.stream_candidate_turn(segment):
            pass
        assert self.last_turn is not None
        return self.last_turn

    async def on_silence(self, elapsed_ms: int) -> AgentTurn | None:
        if self.state not in (InterviewState.INTRO, InterviewState.QUESTIONING):
            return None
        if elapsed_ms < self.nudge_after_ms or self._nudged:
            return None
        self._nudged = True
        self.calls.append("nudge")
        return self._turn("Take your time. Are you still with me?")

    async def close(self) -> AgentTurn:
        self.calls.append("close")
        if self.state in (InterviewState.INTRO, InterviewState.QUESTIONING):
            self.state = InterviewState.CLOSING
            return self._turn(self.closing)
        self.state = InterviewState.ENDED
        return self._turn(self.goodbye, should_end=True)


def make_context(
    interview_id: UUID, *, state: InterviewState = InterviewState.LOBBY
) -> AgentContextOut:
    topic_id = uuid4()
    plan = InterviewPlan(
        interview_id=interview_id,
        band=ExperienceBand.SENIOR_SOFTWARE_ENGINEER,
        minutes_total=50,
        minutes_questioning=40,
        items=[
            PlanItem(
                topic_id=topic_id,
                topic_name="Caching",
                origin=TopicOrigin.SHEET,
                must_cover=True,
                weight=3,
                minutes=10,
                order=0,
                ladders=[
                    Ladder(
                        topic_id=topic_id,
                        title="Cache design",
                        seed_question="How do you choose a caching strategy?",
                    )
                ],
            )
        ],
    )
    interview = Interview(
        id=interview_id,
        requisition_id=uuid4(),
        candidate_id=uuid4(),
        topic_sheet_id=uuid4(),
        region=Region.AP_SOUTH_1,
        band=ExperienceBand.SENIOR_SOFTWARE_ENGINEER,
        scheduled_at=datetime.now(UTC),
        state=state,
        room_name=room_name(interview_id),
    )
    return AgentContextOut(
        interview=interview,
        plan=plan,
        band=ExperienceBand.SENIOR_SOFTWARE_ENGINEER,
        candidate_first_name="Asha",
        resume_summary="Backend engineer, 5 years.",
        closing_script="Thank you for your time. We will be in touch within five working days.",
        language="en",
        region=Region.AP_SOUTH_1,
    )


@pytest.fixture
def interview_id() -> UUID:
    return uuid4()


@pytest.fixture
def monotonic() -> FakeMonotonic:
    return FakeMonotonic()


@pytest.fixture
def clock(monotonic: FakeMonotonic) -> SessionClock:
    c = SessionClock(monotonic=monotonic)
    c.start()
    return c


@pytest.fixture
def publisher() -> FakePublisher:
    return FakePublisher()


@pytest.fixture
def channel(publisher: FakePublisher, clock: SessionClock) -> TextModeChannel:
    return TextModeChannel(publisher, clock)


@pytest.fixture
def room(channel: TextModeChannel, interview_id: UUID) -> FakeRoom:
    return FakeRoom(channel, f"candidate-{interview_id}")


@pytest.fixture
def context(interview_id: UUID) -> AgentContextOut:
    return make_context(interview_id)


@pytest.fixture
def checkpoints() -> MemoryCheckpointStore:
    return MemoryCheckpointStore()


@pytest.fixture
def engine(interview_id: UUID) -> ScriptedEngine:
    return ScriptedEngine(interview_id)
