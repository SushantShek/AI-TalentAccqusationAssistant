"""The post-interview grader only sees the transcript segments that belong to the topic."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from interview_agent.core.models import Speaker, TranscriptSegment
from interview_agent.workers.tasks import topic_window


def _seg(interview_id, speaker: Speaker, text: str, at: int) -> TranscriptSegment:
    return TranscriptSegment(
        interview_id=interview_id, speaker=speaker, text=text, start_ms=at, end_ms=at + 900
    )


def test_topic_window_keeps_only_scored_answers_and_their_questions() -> None:
    interview_id = uuid4()
    java, kafka = uuid4(), uuid4()
    q1 = _seg(interview_id, Speaker.AGENT, "Tell me about concurrency.", 0)
    a1 = _seg(interview_id, Speaker.CANDIDATE, "We used ConcurrentHashMap.", 1000)
    q2 = _seg(
        interview_id, Speaker.AGENT, "Now Kafka: how did you keep consumers idempotent?", 2000
    )
    a2 = _seg(interview_id, Speaker.CANDIDATE, "Idempotency keys per payment intent.", 3000)
    closing = _seg(interview_id, Speaker.AGENT, "Thank you, that is the end.", 4000)
    bye = _seg(interview_id, Speaker.CANDIDATE, "No questions.", 5000)
    evaluations = [
        SimpleNamespace(segment_id=a1.id, topic_id=java),
        SimpleNamespace(segment_id=a2.id, topic_id=kafka),
    ]
    segments = [q1, a1, q2, a2, closing, bye]

    assert [s.text for s in topic_window(segments, evaluations, java)] == [q1.text, a1.text]
    assert [s.text for s in topic_window(segments, evaluations, kafka)] == [q2.text, a2.text]
    # A topic that was never reached gets nothing, so the grader reports no evidence.
    assert topic_window(segments, evaluations, uuid4()) == []
