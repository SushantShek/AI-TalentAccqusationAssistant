"""Interviewer copilot session: curated list, one question at a time, scoring, state."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from interview_agent.config import Settings
from interview_agent.core.copilot import CopilotSession, _one_question
from interview_agent.core.levels import ExperienceBand, LadderAction
from interview_agent.core.models import (
    AnswerScore,
    CopilotQuestionOutput,
    CopilotQuestionSet,
    InterviewPlan,
    Ladder,
    PlanItem,
    Requisition,
    ResumeClaim,
    ResumeProfile,
    Speaker,
    TopicOrigin,
)
from interview_agent.core.planner import TopicPlanner
from interview_agent.providers.llm.mock import MockLLM


def _plan(interview_id: UUID) -> InterviewPlan:
    items = []
    for order, name in enumerate(["Kafka consumers", "Splunk alerting"]):
        topic_id = uuid4()
        ladders = [
            Ladder(
                topic_id=topic_id,
                title=f"{name} {i}",
                seed_question=f"Tell me about {name}, part {i}?",
                starting_level=2,
                answer_guide=f"A strong answer on {name} names a concrete system.",
                references=["Kafka: The Definitive Guide"] if i == 0 else [],
            )
            for i in range(2)
        ]
        items.append(
            PlanItem(
                topic_id=topic_id,
                topic_name=name,
                origin=TopicOrigin.RESUME,
                must_cover=False,
                weight=2,
                target_depth=3,
                minutes=6,
                order=order,
                ladders=ladders,
            )
        )
    return InterviewPlan(
        interview_id=interview_id,
        band=ExperienceBand.TECH_LEAD,
        minutes_total=12,
        minutes_questioning=12,
        items=items,
        generated_by="copilot",
    )


def _settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


async def test_new_topic_hands_out_curated_questions_in_order_and_tracks_asked() -> None:
    iid = uuid4()
    session = CopilotSession(_plan(iid), ExperienceBand.TECH_LEAD, MockLLM(), settings=_settings())
    assert session.current is None and not session.awaiting_answer
    q1 = await session.next("new_topic")
    assert q1 and q1.topic_name == "Kafka consumers" and q1.kind == "seed"
    assert q1.answer_guide and q1.references == ["Kafka: The Definitive Guide"]
    assert session.awaiting_answer
    q2 = await session.next("new_topic")
    assert q2 and q2.topic_name == "Splunk alerting", "a new topic moves to a different topic"
    q3 = await session.next("new_topic")
    assert q3 and q3.topic_name == "Kafka consumers" and q3.title == "Kafka consumers 1"
    q4 = await session.next("new_topic")
    assert q4 and q4.topic_name == "Splunk alerting"
    assert await session.next("new_topic") is None, "the curated list is exhausted"
    assert session.asked_in_topic(q1.topic_id) == 2


async def test_pick_a_topic_explicitly() -> None:
    iid = uuid4()
    plan = _plan(iid)
    session = CopilotSession(plan, ExperienceBand.TECH_LEAD, MockLLM(), settings=_settings())
    splunk = plan.items[1].topic_id
    q = await session.next("new_topic", splunk)
    assert q and q.topic_id == splunk


async def test_record_answer_scores_and_returns_transcript_segments() -> None:
    iid = uuid4()
    llm = MockLLM()
    llm.script_structured(
        AnswerScore(
            correctness=0.9, depth=0.8, specificity=0.9, evidence_quote="we keyed on intent id"
        )
    )
    session = CopilotSession(_plan(iid), ExperienceBand.TECH_LEAD, llm, settings=_settings())
    q = await session.next("new_topic")
    assert q is not None
    segments, evaluation = await session.record_answer("We keyed consumers on the intent id.", iid)
    assert [s.speaker for s in segments] == [Speaker.AGENT, Speaker.CANDIDATE]
    assert segments[0].text == q.question and segments[1].text.startswith("We keyed")
    assert evaluation is not None
    assert evaluation.topic_id == q.topic_id and evaluation.ladder_id == q.ladder_id
    assert evaluation.segment_id == segments[1].id, "the grader finds the answer by segment id"
    assert evaluation.action is LadderAction.CLIMB
    assert not session.awaiting_answer and session.history[-1].answer


async def test_follow_up_uses_the_last_score_and_restores_from_state() -> None:
    iid = uuid4()
    llm = MockLLM()
    llm.script_structured(AnswerScore(correctness=0.9, depth=0.9, specificity=0.9))
    llm.script_text("Understood. What would you change about that design today?")
    plan = _plan(iid)
    session = CopilotSession(plan, ExperienceBand.TECH_LEAD, llm, settings=_settings())
    q = await session.next("new_topic")
    assert q is not None
    await session.record_answer("A thorough answer about partitions and retries.", iid)
    # Rebuild from the persisted state and the stored plan, as the API does on every request.
    restored = CopilotSession(
        plan, ExperienceBand.TECH_LEAD, llm, state=session.to_state(), settings=_settings()
    )
    assert restored.current is not None and restored.current.question == q.question
    follow = await restored.next("follow_up")
    assert follow is not None and follow.kind == "follow_up"
    assert follow.level == q.level + 1, "a strong answer climbs one level"
    assert follow.question.endswith("?") and follow.ladder_id == q.ladder_id
    assert restored.asked_in_topic(q.topic_id) == 1, (
        "a follow-up stays on the same curated question"
    )
    # The follow-up request carried the hint and never the answer guide to the candidate side.
    req = [r for r in llm.requests if r.metadata.get("purpose") == "copilot_follow_up"][-1]
    assert req.metadata["hint"] == "climb" and "never reveal" in req.system


async def test_follow_up_without_an_answer_falls_back_to_a_new_topic_or_hold() -> None:
    iid = uuid4()
    llm = MockLLM()
    llm.script_text("Can you walk me through one concrete example?")
    session = CopilotSession(_plan(iid), ExperienceBand.TECH_LEAD, llm, settings=_settings())
    assert await session.next("follow_up") is not None, "no current question: acts as new topic"
    follow = await session.next("follow_up")
    assert follow is not None and follow.kind == "follow_up" and follow.level == 2, "no score: hold"


def test_one_question_keeps_only_the_first_question() -> None:
    assert _one_question("Sure. How did you size it? And why?") == "Sure. How did you size it?"
    assert _one_question("  Describe the rollout.  ") == "Describe the rollout."
    assert _one_question("") == ""


@pytest.mark.parametrize("claims", [3, 0])
async def test_planner_builds_a_curated_plan_from_claims(claims: int) -> None:
    llm = MockLLM()
    for _ in range(max(claims, 1) * 1):
        llm.script_structured(
            CopilotQuestionSet(
                questions=[
                    CopilotQuestionOutput(
                        title="Did it ship?",
                        question="Walk me through what you personally built there.",
                        answer_guide="Names the system, the decision and the outcome.",
                        references=["Designing Data-Intensive Applications"],
                    ),
                    CopilotQuestionOutput(title="Failure", question="What broke first, and why?"),
                ]
            )
        )
    resume = ResumeProfile(
        candidate_id=uuid4(),
        claims=[
            ResumeClaim(
                kind="project",
                text=f"Built pipeline {i} on Kafka",
                evidence="",
                technologies=["kafka"],
            )
            for i in range(claims)
        ],
    )
    requisition = Requisition(
        title="Tech Lead",
        band=ExperienceBand.TECH_LEAD,
        business_unit="Digital",
        region="ap-south-1",
    )  # type: ignore[arg-type]
    from interview_agent.core.models import Topic, TopicSheet

    sheet = TopicSheet(
        requisition_id=requisition.id,
        version=1,
        topics=[
            Topic(
                name="System design",
                subtopics=["caching"],
                weight=5,
                must_cover=True,
                target_depth=4,
            )
        ],
    )
    plan = await TopicPlanner(settings=_settings()).generate_copilot_plan(
        interview_id=uuid4(), requisition=requisition, sheet=sheet, resume=resume, llm=llm
    )
    assert plan.generated_by == "copilot"
    assert plan.items, "with no claims the sheet fills in"
    for item in plan.items:
        assert not item.excluded and len(item.ladders) == 2
        assert item.origin is (TopicOrigin.RESUME if claims else TopicOrigin.SHEET)
    first = plan.items[0].ladders[0]
    assert first.seed_question.startswith("Walk me through") and first.answer_guide
    assert first.references == ["Designing Data-Intensive Applications"]
