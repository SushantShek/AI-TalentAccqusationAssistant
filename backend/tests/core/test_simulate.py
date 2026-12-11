"""End-to-end scripted interview on the mock LLM."""

from __future__ import annotations

from interview_agent.core.levels import ExperienceBand, Grade
from interview_agent.core.models import InterviewPlan, InterviewState, Speaker
from interview_agent.core.simulate import simulate_interview
from interview_agent.providers.llm.mock import MockLLM

ANSWERS = [
    "Idempotency means a retry of the same charge request produces the same result; we keyed "
    "requests by a client-generated idempotency key stored in Postgres with a unique constraint "
    "and returned the stored response on duplicates, which removed double charges entirely.",
    "When the key store is down we fail closed for charges and queue the request with its key, "
    "because a duplicate charge costs more than a delayed one; for reads we degrade gracefully "
    "and serve from the replica.",
    "We had duplicate charges once when two regions had separate key stores; the post-mortem "
    "moved the key store to a single global table with conditional writes and added a nightly "
    "reconciliation job with alerts on any mismatch.",
    "Across several teams I would standardise the idempotency contract in a shared library and "
    "make the key store a platform service with an SLO, and I would not compromise on the "
    "reconciliation job even under cost pressure.",
    "For partitioning we chose the account id as the key so all events for an account stay "
    "ordered on one partition, and we sized partitions for the peak day with thirty percent "
    "headroom.",
    "Hot partitions showed up for a few enterprise accounts, so we introduced a secondary key for "
    "those and rebalanced with a dual-write window while consumers caught up.",
]


async def test_six_answer_tech_lead_interview_produces_report(
    plan: InterviewPlan, llm: MockLLM, settings
) -> None:  # type: ignore[no-untyped-def]
    result = await simulate_interview(
        plan=plan,
        band=ExperienceBand.TECH_LEAD,
        llm=llm,
        candidate_answers=ANSWERS,
        settings=settings,
    )
    assert result.final_state is InterviewState.ENDED
    assert result.agent_turns[0].state is InterviewState.INTRO
    assert any(t.state is InterviewState.CLOSING for t in result.agent_turns)
    assert result.agent_turns[-1].should_end
    candidate_segments = [s for s in result.segments if s.speaker is Speaker.CANDIDATE]
    assert len(candidate_segments) == len(ANSWERS) + 2  # readiness + process reply
    assert len(result.evaluations) >= 4

    report = result.report
    assert report.topic_grades, "at least one topic was graded"
    graded = [t for t in report.topic_grades if t.grade is not Grade.NOT_ENOUGH_EVIDENCE]
    assert graded
    segment_ids = {s.id for s in result.segments}
    for tg in report.topic_grades:
        assert tg.evidence_segment_ids, "every grade points at transcript evidence"
        assert set(tg.evidence_segment_ids) <= segment_ids
    assert report.line_grades and all(
        set(lg.evidence_segment_ids) <= segment_ids for lg in report.line_grades
    )
    assert report.band_fit_rationale and report.summary and report.next_steps
    assert report.model_json["topics"], "verbatim model output is kept"
    assert result.post_topic_grades and result.live_topic_grades
    assert "candidate:" in result.transcript_text and "agent:" in result.transcript_text


async def test_simulation_never_leaks_tier_c(plan: InterviewPlan, llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    result = await simulate_interview(
        plan=plan,
        band=ExperienceBand.TECH_LEAD,
        llm=llm,
        candidate_answers=ANSWERS[:3],
        settings=settings,
    )
    for turn in result.agent_turns:
        lowered = turn.text.lower()
        assert "score" not in lowered and "rubric" not in lowered and "level " not in lowered
    assert not any(f.kind.value == "disclosure_blocked" for f in result.flags)
