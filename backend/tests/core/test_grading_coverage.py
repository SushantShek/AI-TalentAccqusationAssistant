"""Regression tests: grades never claim more evidence than the candidate gave."""

from __future__ import annotations

from uuid import uuid4

import pytest

from interview_agent.core.grading import PostInterviewGrader, band_fit_for
from interview_agent.core.levels import Confidence, ExperienceBand, Grade
from interview_agent.core.models import BandFit, Speaker, TopicGrade, TranscriptSegment
from interview_agent.providers.llm.mock import MockLLM


def _segment(interview_id, speaker: Speaker, text: str, at: int) -> TranscriptSegment:
    return TranscriptSegment(
        interview_id=interview_id, speaker=speaker, text=text, start_ms=at, end_ms=at + 1000
    )


async def test_post_grader_reports_not_enough_evidence_for_a_single_answer() -> None:
    """Two ladders cannot each claim a scored answer when the candidate gave only one."""
    interview_id = uuid4()
    topic_id = uuid4()
    ladders = [
        {"id": str(uuid4()), "title": "consistency", "seed_question": "q1"},
        {"id": str(uuid4()), "title": "partitioning", "seed_question": "q2"},
    ]
    segments = [
        _segment(interview_id, Speaker.AGENT, "Walk me through consistency.", 0),
        _segment(interview_id, Speaker.CANDIDATE, "No questions, thank you.", 2000),
    ]
    lines, topic = await PostInterviewGrader().grade_topic(
        interview_id=interview_id,
        topic_id=topic_id,
        topic_name="Distributed systems",
        band=ExperienceBand.TECH_LEAD,
        ladders=ladders,
        segments=segments,
        llm=MockLLM(),
    )
    assert sum(lg.scored_answers for lg in lines) <= 1
    assert topic.grade is Grade.NOT_ENOUGH_EVIDENCE
    assert topic.level is None


@pytest.mark.parametrize("graded_count,expected", [(1, BandFit.UNDETERMINED), (3, BandFit.AT_BAND)])
def test_band_fit_needs_most_must_cover_topics_graded(graded_count: int, expected: BandFit) -> None:
    interview_id = uuid4()
    must_cover = [uuid4() for _ in range(4)]
    grades: list[TopicGrade] = []
    for i, tid in enumerate(must_cover):
        graded = i < graded_count
        grades.append(
            TopicGrade(
                interview_id=interview_id,
                topic_id=tid,
                topic_name=f"Topic {i}",
                level=3 if graded else None,
                grade=Grade.HIGH_INTERMEDIATE if graded else Grade.NOT_ENOUGH_EVIDENCE,
                confidence=Confidence.MEDIUM if graded else Confidence.LOW,
            )
        )
    fit, rationale = band_fit_for(grades, must_cover)
    assert fit is expected
    if expected is BandFit.UNDETERMINED:
        assert "Only 1 of 4 must-cover topics" in rationale
        assert "Not enough coverage" in rationale
