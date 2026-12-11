"""Fixtures and scripted sidecar stubs for the engine tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from uuid import UUID, uuid4

import pytest

from interview_agent.config import Settings
from interview_agent.core.engine import InterviewEngine
from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import (
    AnswerScore,
    ClarificationVerdict,
    DriftLabel,
    DriftVerdict,
    InterviewPlan,
    Region,
    Requisition,
    ResumeClaim,
    ResumeProfile,
    Speaker,
    TopicSheet,
    TranscriptSegment,
)
from interview_agent.core.parsers.topic_sheet import parse_topic_sheet
from interview_agent.core.planner import TopicPlanner
from interview_agent.providers.llm.mock import MockLLM

SHEET_CSV = b"""topic,subtopics,weight,must_cover,target_depth,band_notes
Distributed systems,"consistency;partitioning;idempotency",5,true,4,"TL+: incident stories"
Java and JVM,"concurrency;GC;memory model",4,true,3,"SE: fundamentals; Sr SE: tuning"
Cloud architecture (AWS),"IAM;networking;cost",3,false,3,
Testing strategy,"unit;contract;chaos",2,true,2,
System design,"capacity;caching;queues",5,true,4,"Architect: multi-region"
"""

CLOSING_SCRIPT = "The team will review the conversation and be in touch within five working days."


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture
def llm() -> MockLLM:
    return MockLLM()


@pytest.fixture
def requisition() -> Requisition:
    return Requisition(
        title="Tech Lead, Payments",
        band=ExperienceBand.TECH_LEAD,
        business_unit="Payments",
        region=Region.AP_SOUTH_1,
        closing_script=CLOSING_SCRIPT,
    )


@pytest.fixture
def topic_sheet(requisition: Requisition) -> TopicSheet:
    return TopicSheet(
        requisition_id=requisition.id,
        topics=parse_topic_sheet(SHEET_CSV, "sheet.csv"),
        source_format="csv",
    )


@pytest.fixture
def resume_profile() -> ResumeProfile:
    return ResumeProfile(
        candidate_id=uuid4(),
        stated_years=9,
        claims=[
            ResumeClaim(
                kind="project",
                text="Moved the billing service to Kafka",
                evidence=(
                    "Led the migration of the billing service to Kafka with idempotent consumers."
                ),
                technologies=["kafka", "idempotency"],
            ),
            ResumeClaim(
                kind="skill",
                text="Java",
                evidence="Skills: Java (9 years), Spring Boot",
                years=9,
                technologies=["java"],
            ),
            ResumeClaim(
                kind="achievement",
                text="Cut p99 latency by 40% with Redis caching",
                evidence="Cut p99 latency by 40% by introducing Redis caching before Postgres.",
                technologies=["redis", "caching"],
            ),
            ResumeClaim(
                kind="skill",
                text="Terraform and GitHub Actions pipelines",
                evidence="Built CI/CD with Terraform and GitHub Actions.",
                technologies=["terraform", "github actions"],
            ),
        ],
    )


@pytest.fixture
async def plan(
    requisition: Requisition,
    topic_sheet: TopicSheet,
    resume_profile: ResumeProfile,
    llm: MockLLM,
    settings: Settings,
) -> InterviewPlan:
    planner = TopicPlanner(settings=settings)
    return await planner.generate_plan(
        interview_id=uuid4(),
        requisition=requisition,
        sheet=topic_sheet,
        resume=resume_profile,
        llm=llm,
    )


# --------------------------------------------------------------------------------------
# Scripted sidecars
# --------------------------------------------------------------------------------------


def score_of(value: float, **overrides: object) -> AnswerScore:
    data: dict[str, object] = {
        "correctness": value,
        "depth": value,
        "specificity": value,
        "evidence_quote": "scripted",
        "notes": "scripted",
    }
    data.update(overrides)
    return AnswerScore.model_validate(data)


class ScriptedScorer:
    """Returns scripted composites in order; repeats the last one when exhausted."""

    def __init__(self, *values: float | AnswerScore, delay_s: float = 0.0) -> None:
        self._values = list(values) or [0.9]
        self._delay = delay_s
        self.calls = 0

    async def run(self, **_: object) -> AnswerScore:
        self.calls += 1
        if self._delay:
            await asyncio.sleep(self._delay)
        value = self._values.pop(0) if len(self._values) > 1 else self._values[0]
        return value if isinstance(value, AnswerScore) else score_of(value)


class ScriptedDrift:
    def __init__(self, *labels: DriftLabel) -> None:
        self._labels = list(labels) or [DriftLabel.ON_TOPIC]

    async def run(self, **_: object) -> DriftVerdict:
        label = self._labels.pop(0) if len(self._labels) > 1 else self._labels[0]
        return DriftVerdict(label=label, confidence=0.9, rationale="scripted")


class ScriptedClarifier:
    def __init__(self, *verdicts: bool | ClarificationVerdict) -> None:
        self._verdicts = list(verdicts) or [False]

    async def run(self, **_: object) -> ClarificationVerdict:
        v = self._verdicts.pop(0) if len(self._verdicts) > 1 else self._verdicts[0]
        if isinstance(v, ClarificationVerdict):
            return v
        return ClarificationVerdict(is_clarification_request=v, kind="restate" if v else "none")


class ManualClock:
    def __init__(self, ms: int = 0) -> None:
        self.ms = ms

    def __call__(self) -> int:
        return self.ms

    def advance(self, ms: int) -> None:
        self.ms += ms


EngineFactory = Callable[..., InterviewEngine]


@pytest.fixture
def make_engine(llm: MockLLM, settings: Settings) -> Callable[..., InterviewEngine]:
    def factory(
        plan: InterviewPlan,
        *,
        scores: tuple[float | AnswerScore, ...] = (0.9,),
        drift: tuple[DriftLabel, ...] = (),
        clarifications: tuple[bool | ClarificationVerdict, ...] = (),
        clock: ManualClock | None = None,
        checkpoint: object | None = None,
        band: ExperienceBand = ExperienceBand.TECH_LEAD,
    ) -> InterviewEngine:
        engine = InterviewEngine(
            plan,
            band,
            llm,
            candidate_first_name="Asha",
            closing_script=CLOSING_SCRIPT,
            settings=settings,
            checkpoint=checkpoint,  # type: ignore[arg-type]
            clock=clock,
        )
        engine.scorer = ScriptedScorer(*scores)  # type: ignore[assignment]
        engine.drift = ScriptedDrift(*drift)  # type: ignore[assignment]
        engine.clarifier = ScriptedClarifier(*clarifications)  # type: ignore[assignment]
        return engine

    return factory


class Candidate:
    """Feeds candidate turns with monotonically increasing timestamps."""

    def __init__(self, engine: InterviewEngine, clock: ManualClock | None = None) -> None:
        self.engine = engine
        self.clock = clock
        self.t_ms = 0

    def segment(self, text: str, *, seconds: int = 30) -> TranscriptSegment:
        start = self.t_ms + 1000
        self.t_ms = start + seconds * 1000
        if self.clock is not None and self.clock.ms < self.t_ms:
            self.clock.ms = self.t_ms
        return TranscriptSegment(
            interview_id=self.engine.plan.interview_id,
            speaker=Speaker.CANDIDATE,
            text=text,
            start_ms=start,
            end_ms=self.t_ms,
        )

    async def says(self, text: str, *, seconds: int = 30):  # type: ignore[no-untyped-def]
        return await self.engine.on_candidate_turn(self.segment(text, seconds=seconds))


@pytest.fixture
def candidate() -> Callable[[InterviewEngine, ManualClock | None], Candidate]:
    def factory(engine: InterviewEngine, clock: ManualClock | None = None) -> Candidate:
        return Candidate(engine, clock)

    return factory


GOOD_ANSWER = (
    "Idempotency means a retry of the same charge produces the same result; we keyed requests "
    "by a client-generated key stored with a unique constraint and returned the stored response "
    "on duplicates, which removed double charges entirely."
)


def topic_ids(plan: InterviewPlan) -> list[UUID]:
    return [i.topic_id for i in plan.active_items]
