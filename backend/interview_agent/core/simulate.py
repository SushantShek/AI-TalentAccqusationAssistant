"""Scripted end-to-end interview against any LLM provider (tests and ``make demo``).

Feeds candidate answers in order through the live engine, closes, then runs the
post-interview grader and report synthesis, returning everything that was produced.
"""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from interview_agent.config import Settings
from interview_agent.core.engine import InterviewEngine
from interview_agent.core.grading import PostInterviewGrader
from interview_agent.core.interfaces import AgentTurn
from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import (
    IntegrityFlag,
    InterviewPlan,
    InterviewState,
    LineGrade,
    Report,
    Speaker,
    TopicGrade,
    TranscriptSegment,
    TurnEvaluation,
)
from interview_agent.providers.base import LLMProvider

DEFAULT_CLOSING_SCRIPT = (
    "Thank you for your time today. The team will review the conversation and be in touch "
    "within five working days."
)


class SimulationResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    plan: InterviewPlan
    agent_turns: list[AgentTurn] = Field(default_factory=list)
    segments: list[TranscriptSegment] = Field(default_factory=list)
    evaluations: list[TurnEvaluation] = Field(default_factory=list)
    flags: list[IntegrityFlag] = Field(default_factory=list)
    live_line_grades: list[LineGrade] = Field(default_factory=list)
    live_topic_grades: list[TopicGrade] = Field(default_factory=list)
    post_line_grades: list[LineGrade] = Field(default_factory=list)
    post_topic_grades: list[TopicGrade] = Field(default_factory=list)
    report: Report
    final_state: InterviewState

    @property
    def transcript_text(self) -> str:
        return "\n".join(f"{s.speaker.value}: {s.text}" for s in self.segments)


async def simulate_interview(
    *,
    plan: InterviewPlan,
    band: ExperienceBand,
    llm: LLMProvider,
    candidate_answers: list[str],
    candidate_first_name: str = "Asha",
    closing_script: str = DEFAULT_CLOSING_SCRIPT,
    settings: Settings | None = None,
    seconds_per_answer: int = 45,
    readiness_reply: str = "Yes, I am ready.",
    process_reply: str = "No questions, thank you.",
) -> SimulationResult:
    clock_ms = 0

    def clock() -> int:
        return clock_ms

    engine = InterviewEngine(
        plan,
        band,
        llm,
        candidate_first_name=candidate_first_name,
        closing_script=closing_script,
        settings=settings,
        clock=clock,
    )
    turns: list[AgentTurn] = []
    topic_of_segment: dict[UUID, UUID | None] = {}

    def note_agent(turn: AgentTurn) -> None:
        turns.append(turn)
        topic_of_segment[engine.segments[-1].id] = turn.topic_id

    note_agent(await engine.start())
    current_topic: UUID | None = None

    async def candidate_says(text: str) -> AgentTurn:
        nonlocal clock_ms, current_topic
        start = clock_ms + 1_000
        clock_ms = start + seconds_per_answer * 1_000
        segment = TranscriptSegment(
            interview_id=plan.interview_id,
            speaker=Speaker.CANDIDATE,
            text=text,
            start_ms=start,
            end_ms=clock_ms,
        )
        topic_of_segment[segment.id] = current_topic
        turn = await engine.on_candidate_turn(segment)
        note_agent(turn)
        current_topic = turn.topic_id
        return turn

    turn = await candidate_says(readiness_reply)
    current_topic = turn.topic_id
    for answer in candidate_answers:
        if engine.state is not InterviewState.QUESTIONING:
            break
        turn = await candidate_says(answer)
    if engine.state is InterviewState.QUESTIONING:
        note_agent(await engine.close())
    if engine.state is InterviewState.CLOSING:
        await candidate_says(process_reply)
    if engine.state is not InterviewState.ENDED:
        note_agent(await engine.close())

    live_lines, live_topics = engine.compute_live_grades()

    must_cover_ids = {i.topic_id for i in plan.items if i.must_cover}
    grader = PostInterviewGrader(
        settings=settings,
        must_cover_ids=must_cover_ids,
        next_band_probe_results=engine.probe_results,
    )
    post_lines: list[LineGrade] = []
    post_topics: list[TopicGrade] = []
    for item in engine.plan.active_items:
        segs = [s for s in engine.segments if topic_of_segment.get(s.id) == item.topic_id]
        if not any(s.speaker is Speaker.CANDIDATE for s in segs):
            continue
        lines, topic_grade = await grader.grade_topic(
            interview_id=plan.interview_id,
            topic_id=item.topic_id,
            topic_name=item.topic_name,
            band=band,
            ladders=[
                {"id": str(lad.id), "title": lad.title, "seed_question": lad.seed_question}
                for lad in item.ladders
            ],
            segments=segs,
            llm=llm,
        )
        post_lines.extend(lines)
        post_topics.append(topic_grade)

    report = await grader.synthesise_report(
        interview_id=plan.interview_id,
        band=band,
        live_topic_grades=live_topics,
        post_topic_grades=post_topics,
        line_grades=[*live_lines, *post_lines],
        llm=llm,
    )
    report.integrity_flags = list(engine.flags)
    return SimulationResult(
        plan=engine.plan,
        agent_turns=turns,
        segments=list(engine.segments),
        evaluations=list(engine.evaluations),
        flags=list(engine.flags),
        live_line_grades=live_lines,
        live_topic_grades=live_topics,
        post_line_grades=post_lines,
        post_topic_grades=post_topics,
        report=report,
        final_state=engine.state,
    )


# --------------------------------------------------------------------------------------
# ``python -m interview_agent.core.simulate`` : a scripted Tech Lead interview on the
# configured LLM provider (mock by default). Prints the transcript and the report.
# --------------------------------------------------------------------------------------

DEMO_SHEET_CSV = b"""topic,subtopics,weight,must_cover,target_depth,band_notes
Distributed systems,"consistency;partitioning;idempotency",5,true,4,"TL+: incident stories"
Java and JVM,"concurrency;GC;memory model",4,true,3,"SE: fundamentals; Sr SE: tuning"
Cloud architecture (AWS),"IAM;networking;cost",3,false,3,
Testing strategy,"unit;contract;chaos",2,true,2,
System design,"capacity;caching;queues",5,true,4,"Architect: multi-region"
"""

DEMO_ANSWERS = [
    "We moved billing to Kafka because the nightly batch could not keep up. I designed "
    "idempotent consumers keyed on the payment intent id so replays were safe.",
    "Idempotency means the same request applied twice has the same effect as once. For a "
    "charge API we store the idempotency key with the response and return it on retries.",
    "If the key store is down I would fail closed for new charges but allow reads, and "
    "fall back to a short-lived local cache with the risk of a duplicate within that window.",
    "We had duplicates once when a consumer rebalanced mid-commit. The post-mortem moved "
    "the key write into the same transaction as the ledger entry and added a reconciliation job.",
    "What exactly do you mean by memory model here?",
    "The Java memory model defines happens-before; volatile gives visibility, synchronized "
    "gives both visibility and atomicity, and we used ConcurrentHashMap for shared caches.",
    "By the way, did you watch the football last weekend? It was a great match.",
    "For GC we profiled with async-profiler, moved to G1 with a tuned region size, and cut "
    "p99 pauses from 400 ms to under 50 ms.",
    "I think contract tests between services caught most integration bugs; we ran chaos "
    "experiments in staging to validate retries and circuit breakers.",
    "For capacity I start from peak requests per second, add headroom for failover, and "
    "cache the read-heavy paths in Redis with explicit invalidation.",
]


async def run_demo() -> SimulationResult:
    from uuid import uuid4

    from interview_agent.core.models import (
        Region,
        Requisition,
        ResumeClaim,
        ResumeProfile,
        TopicSheet,
    )
    from interview_agent.core.parsers.topic_sheet import parse_topic_sheet
    from interview_agent.core.planner import TopicPlanner
    from interview_agent.providers.registry import build_llm

    llm = build_llm()
    requisition = Requisition(
        title="Tech Lead, Payments",
        band=ExperienceBand.TECH_LEAD,
        business_unit="Digital",
        region=Region.AP_SOUTH_1,
    )
    sheet = TopicSheet(
        requisition_id=requisition.id,
        topics=parse_topic_sheet(DEMO_SHEET_CSV, "sheet.csv"),
        source_format="csv",
    )
    resume = ResumeProfile(
        candidate_id=uuid4(),
        stated_years=9,
        claims=[
            ResumeClaim(
                kind="project",
                text="Moved the billing service to Kafka",
                evidence="Led the billing service migration to Kafka with idempotent consumers.",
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
        ],
    )
    plan = await TopicPlanner().generate_plan(
        interview_id=uuid4(), requisition=requisition, sheet=sheet, resume=resume, llm=llm
    )
    return await simulate_interview(
        plan=plan, band=requisition.band, llm=llm, candidate_answers=DEMO_ANSWERS
    )


def _print_demo(result: SimulationResult) -> None:
    from interview_agent.core.levels import GRADE_LABELS

    print("=== PLAN ===")
    for item in result.plan.active_items:
        flag = " must-cover" if item.must_cover else ""
        origin = item.origin.value
        print(f"- {item.order + 1}. {item.topic_name} [{origin}]{flag} {item.minutes:.0f} min")
    print("\n=== TRANSCRIPT ===")
    for seg in result.segments:
        print(f"[{seg.start_ms / 1000:6.1f}s] {seg.speaker.value:9s} {seg.text}")
    print("\n=== INTEGRITY / GUARD FLAGS ===")
    for f in result.flags:
        print(f"- {f.kind.value} at {f.start_ms / 1000:.1f}s {f.details}")
    print("\n=== REPORT ===")
    r = result.report
    print(f"status={r.status.value} band={r.band.value} band_fit={r.band_fit.value}")
    print(f"rationale: {r.band_fit_rationale}")
    print(f"summary: {r.summary}")
    for tg in r.topic_grades:
        print(
            f"- {tg.topic_name}: {GRADE_LABELS[tg.grade]} (level {tg.level}, "
            f"confidence {tg.confidence.value}{', DISAGREEMENT' if tg.disagreement else ''}) "
            f"evidence={len(tg.evidence_segment_ids)} segments"
        )
    print(f"final state: {result.final_state.value}")


if __name__ == "__main__":
    import asyncio

    _print_demo(asyncio.run(run_demo()))
