"""Engine entry points the API, workers and voice agent call.

The engine package implements these (planner, live engine, grader). Keeping the
signatures here lets the other components be built in parallel against one contract.
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, Field

from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import (
    Checkpoint,
    DisclosureVerdict,
    IntegrityFlag,
    InterviewPlan,
    InterviewState,
    LineGrade,
    Report,
    Requisition,
    ResumeProfile,
    TopicGrade,
    TopicSheet,
    TranscriptSegment,
    TurnEvaluation,
)
from interview_agent.providers.base import LLMProvider


class AgentTurn(BaseModel):
    """What the live engine produces after each candidate turn (or on start/close)."""

    text: str
    state: InterviewState
    evaluations: list[TurnEvaluation] = Field(default_factory=list)
    flags: list[IntegrityFlag] = Field(default_factory=list)
    disclosure: DisclosureVerdict | None = None
    checkpoint: Checkpoint
    topic_id: UUID | None = None
    ladder_id: UUID | None = None
    level: int | None = None
    should_end: bool = False


class Planner(Protocol):
    async def generate_plan(
        self,
        *,
        interview_id: UUID,
        requisition: Requisition,
        sheet: TopicSheet,
        resume: ResumeProfile,
        llm: LLMProvider,
        minutes_total: float = 50.0,
    ) -> InterviewPlan: ...

    async def generate_copilot_plan(
        self,
        *,
        interview_id: UUID,
        requisition: Requisition,
        sheet: TopicSheet | None,
        resume: ResumeProfile,
        llm: LLMProvider,
        questions_per_topic: int = 2,
        max_topics: int = 12,
    ) -> InterviewPlan: ...

    def replan(
        self, plan: InterviewPlan, *, item_index: int, minutes_left: float
    ) -> InterviewPlan: ...


class LiveEngine(Protocol):
    """Drives one interview conversation. Constructed per room by the voice agent."""

    async def start(self) -> AgentTurn: ...

    async def on_candidate_turn(self, segment: TranscriptSegment) -> AgentTurn: ...

    async def on_silence(self, elapsed_ms: int) -> AgentTurn | None: ...

    async def close(self) -> AgentTurn: ...

    @property
    def checkpoint(self) -> Checkpoint: ...


class Grader(Protocol):
    async def grade_topic(
        self,
        *,
        interview_id: UUID,
        topic_id: UUID,
        topic_name: str,
        band: ExperienceBand,
        ladders: list[dict[str, str]],
        segments: list[TranscriptSegment],
        llm: LLMProvider,
    ) -> tuple[list[LineGrade], TopicGrade]: ...

    async def synthesise_report(
        self,
        *,
        interview_id: UUID,
        band: ExperienceBand,
        live_topic_grades: list[TopicGrade],
        post_topic_grades: list[TopicGrade],
        line_grades: list[LineGrade],
        llm: LLMProvider,
    ) -> Report: ...
