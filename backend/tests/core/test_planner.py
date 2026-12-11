"""Planner: merge origins, allocation, ordering, ladders, replan, band mismatch."""

from __future__ import annotations

from uuid import uuid4

import pytest

from interview_agent.config import Settings
from interview_agent.core.engine import is_question
from interview_agent.core.levels import ExperienceBand, band_profile
from interview_agent.core.matching import (
    EmbeddingTopicMatcher,
    LexicalTopicMatcher,
    jaccard,
    tokenize,
)
from interview_agent.core.models import (
    InterviewPlan,
    Region,
    Requisition,
    ResumeClaim,
    ResumeProfile,
    Topic,
    TopicOrigin,
    TopicSheet,
)
from interview_agent.core.planner import TopicPlanner
from interview_agent.providers.llm.mock import MockLLM


def _item(plan: InterviewPlan, name: str):  # type: ignore[no-untyped-def]
    return next(i for i in plan.items if i.topic_name == name)


async def test_merge_marks_origins(plan: InterviewPlan, resume_profile: ResumeProfile) -> None:
    ds = _item(plan, "Distributed systems")
    assert ds.origin is TopicOrigin.BOTH
    kafka_claim = next(c for c in resume_profile.claims if "Kafka" in c.text)
    assert kafka_claim.id in ds.resume_claim_ids
    assert _item(plan, "Testing strategy").origin is TopicOrigin.SHEET
    resume_only = [i for i in plan.items if i.origin is TopicOrigin.RESUME]
    assert len(resume_only) == 1
    assert "Terraform" in resume_only[0].topic_name
    assert not resume_only[0].must_cover


async def test_must_cover_allocated_first_and_kept(plan: InterviewPlan) -> None:
    active = plan.active_items
    must = [i for i in active if i.must_cover]
    assert len(must) == 4, "every must-cover topic survives a 40-minute budget"
    optional = [i for i in plan.items if not i.must_cover and i.origin is TopicOrigin.SHEET]
    assert all(i.cut_for_time for i in optional if i.excluded)
    assert sum(i.minutes for i in active) <= plan.minutes_questioning + 0.5
    heaviest = max(must, key=lambda i: i.weight)
    lightest = min(must, key=lambda i: i.weight)
    assert heaviest.minutes > lightest.minutes
    assert all(i.minutes >= 3 for i in active)


async def test_resume_only_capped_at_budget_share(
    requisition: Requisition, topic_sheet: TopicSheet, llm: MockLLM, settings: Settings
) -> None:
    claims = [
        ResumeClaim(
            kind="skill", text=f"Exotic skill {i} in {t}", evidence=f"Used {t}.", technologies=[t]
        )
        for i, t in enumerate(["cobol", "fortran", "haskell", "erlang", "ocaml", "prolog", "lisp"])
    ]
    resume = ResumeProfile(candidate_id=uuid4(), claims=claims)
    plan = await TopicPlanner(settings=settings).generate_plan(
        interview_id=uuid4(), requisition=requisition, sheet=topic_sheet, resume=resume, llm=llm
    )
    resume_items = [i for i in plan.items if i.origin is TopicOrigin.RESUME and not i.excluded]
    assert resume_items
    total = sum(i.minutes for i in resume_items)
    assert total <= settings.resume_only_budget_share * plan.minutes_questioning + 1e-6
    assert all(
        i.excluded and i.cut_for_time
        for i in plan.items
        if i.origin is TopicOrigin.RESUME and i not in resume_items
    )


async def test_ordering_opens_on_strongest_claim_and_interleaves(plan: InterviewPlan) -> None:
    active = plan.active_items
    assert active[0].origin is TopicOrigin.BOTH
    origins = [i.origin for i in active]
    resume_pos = origins.index(TopicOrigin.RESUME)
    last_must = max(idx for idx, i in enumerate(active) if i.must_cover)
    assert resume_pos < last_must, "resume-only verification is interleaved, not appended"
    sheet_optional = [
        idx for idx, i in enumerate(active) if not i.must_cover and i.origin is TopicOrigin.SHEET
    ]
    assert all(idx > last_must for idx in sheet_optional)


async def test_ladders_are_band_appropriate(plan: InterviewPlan) -> None:
    profile = band_profile(ExperienceBand.TECH_LEAD)
    for item in plan.active_items:
        assert 1 <= len(item.ladders) <= 2
        for ladder in item.ladders:
            assert ladder.starting_level == profile.starting_level == 2
            assert is_question(ladder.seed_question)
            assert ladder.next_band_probe, "Tech Lead has a next band, so a probe exists"
            assert ladder.minutes > 0
    heavy = _item(plan, "Distributed systems")
    assert len(heavy.ladders) == 2
    assert heavy.ladders[0].max_level == 4


async def test_senior_architect_has_no_next_band_probe(
    topic_sheet: TopicSheet, resume_profile: ResumeProfile, llm: MockLLM, settings: Settings
) -> None:
    req = Requisition(
        title="Senior Architect",
        band=ExperienceBand.SENIOR_ARCHITECT,
        business_unit="x",
        region=Region.US_EAST_1,
    )
    plan = await TopicPlanner(settings=settings).generate_plan(
        interview_id=uuid4(), requisition=req, sheet=topic_sheet, resume=resume_profile, llm=llm
    )
    assert all(lad.next_band_probe is None for i in plan.items for lad in i.ladders)


async def test_band_mismatch_note(
    topic_sheet: TopicSheet, resume_profile: ResumeProfile, llm: MockLLM, settings: Settings
) -> None:
    req = Requisition(
        title="Senior SE",
        band=ExperienceBand.SENIOR_SOFTWARE_ENGINEER,
        business_unit="x",
        region=Region.EU_CENTRAL_1,
    )
    resume_profile.stated_years = 12
    plan = await TopicPlanner(settings=settings).generate_plan(
        interview_id=uuid4(), requisition=req, sheet=topic_sheet, resume=resume_profile, llm=llm
    )
    assert plan.band_mismatch_note is not None
    assert "Senior Tech Lead" in plan.band_mismatch_note
    resume_profile.stated_years = 5
    plan2 = await TopicPlanner(settings=settings).generate_plan(
        interview_id=uuid4(), requisition=req, sheet=topic_sheet, resume=resume_profile, llm=llm
    )
    assert plan2.band_mismatch_note is None


async def test_replan_drops_optional_first(plan: InterviewPlan, settings: Settings) -> None:
    planner = TopicPlanner(settings=settings)
    needed = sum(i.minutes for i in plan.active_items[1:])
    new = planner.replan(plan, item_index=1, minutes_left=needed - 4.5)
    assert new.version == plan.version + 1
    dropped = [i for i in new.items if i.excluded and not plan.items[0].excluded and i.cut_for_time]
    assert dropped
    assert all(not i.must_cover for i in dropped if i.origin is not TopicOrigin.RESUME) or all(
        not i.must_cover for i in dropped
    )
    assert all(not i.excluded for i in new.items if i.must_cover)
    assert sum(i.minutes for i in new.active_items[1:]) <= needed - 4.5 + 0.5
    # The topic already covered is untouched.
    assert new.active_items[0].topic_id == plan.active_items[0].topic_id


async def test_replan_shortens_ladders_before_cutting_must_cover(
    plan: InterviewPlan, settings: Settings
) -> None:
    planner = TopicPlanner(settings=settings)
    future = plan.active_items[1:]
    optional_minutes = sum(i.minutes for i in future if not i.must_cover)
    must_minutes = sum(i.minutes for i in future if i.must_cover)
    new = planner.replan(plan, item_index=1, minutes_left=must_minutes - 6)
    assert optional_minutes >= 0
    future_new = new.active_items[1:]
    assert all(i.must_cover for i in future_new), "optional topics went first"
    assert any(
        len(i.ladders) == 1 for i in future_new if len(_item(plan, i.topic_name).ladders) == 2
    )
    assert all(not i.excluded for i in new.items if i.must_cover)


async def test_replan_never_silently_drops_must_cover(
    plan: InterviewPlan, settings: Settings
) -> None:
    planner = TopicPlanner(settings=settings)
    new = planner.replan(plan, item_index=1, minutes_left=4.0)
    excluded_must = [i for i in new.items if i.must_cover and i.excluded]
    assert excluded_must, "with four minutes left some must-cover topics cannot fit"
    assert all(i.cut_for_time for i in excluded_must)
    assert sum(i.minutes for i in new.active_items[1:]) <= 4.0 + 0.5
    assert new.generated_by.startswith("planner.replan")


async def test_replan_with_enough_time_changes_nothing(
    plan: InterviewPlan, settings: Settings
) -> None:
    planner = TopicPlanner(settings=settings)
    new = planner.replan(plan, item_index=1, minutes_left=200)
    assert [i.topic_id for i in new.active_items] == [i.topic_id for i in plan.active_items]
    assert [i.minutes for i in new.active_items] == [i.minutes for i in plan.active_items]


def test_lexical_matcher_scores_overlap() -> None:
    matcher = LexicalTopicMatcher()
    topic = Topic(
        name="Distributed systems", subtopics=["consistency", "partitioning", "idempotency"]
    )
    strong = ResumeClaim(
        kind="project",
        text="Idempotent consumers for a partitioned Kafka topic",
        evidence="x",
        technologies=["kafka"],
    )
    weak = ResumeClaim(kind="skill", text="Photoshop", evidence="x", technologies=["photoshop"])
    assert matcher.score(strong, topic) >= 0.3
    assert matcher.score(weak, topic) == 0.0
    assert jaccard(tokenize("caching redis"), tokenize("redis caching layer")) > 0.5


def test_embedding_matcher_hook_uses_cosine() -> None:
    vectors = {
        "java concurrency": [1.0, 0.0],
        "Java and JVM concurrency GC": [0.9, 0.1],
        "Painting": [0.0, 1.0],
    }
    matcher = EmbeddingTopicMatcher(lambda text: vectors.get(text, [0.5, 0.5]))
    topic = Topic(name="Java and JVM", subtopics=["concurrency", "GC"])
    claim = ResumeClaim(kind="skill", text="java", evidence="x", technologies=["concurrency"])
    far = ResumeClaim(kind="skill", text="Painting", evidence="x")
    assert matcher.score(claim, topic) > matcher.score(far, topic)


@pytest.mark.parametrize("weight,expected", [(1, 6.0), (3, 7.0), (5, 8.0)])
def test_ladder_minutes_follow_weight(weight: int, expected: float) -> None:
    from interview_agent.core.levels import ladder_minutes

    assert ladder_minutes(weight) == expected


def test_imperative_seed_questions_are_usable() -> None:
    from interview_agent.core.planner import _usable_question

    assert _usable_question("Walk me through how you built the batching for that add-on.")
    assert _usable_question("Describe a time a retry produced duplicates and what you changed.")
    assert _usable_question("How did you make that operation idempotent?")
    assert not _usable_question("Idempotency."), "too short to be a question"
    assert not _usable_question("The candidate has nine years of experience."), "a statement"
