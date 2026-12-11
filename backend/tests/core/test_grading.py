"""Grading helpers and the post-interview grader."""

from __future__ import annotations

from uuid import uuid4

from interview_agent.core.grading import (
    LineGradeOutput,
    PostInterviewGrader,
    TopicGradeOutput,
    band_fit_for,
    confidence_for,
    line_grade_from_evaluations,
    merge_live_and_post,
    roll_up_topic,
    topic_grade_from_lines,
)
from interview_agent.core.levels import Confidence, ExperienceBand, Grade, LadderAction
from interview_agent.core.models import (
    BandFit,
    LineGrade,
    Speaker,
    TopicGrade,
    TranscriptSegment,
    TurnEvaluation,
)
from interview_agent.providers.llm.mock import MockLLM

IID = uuid4()


def _eval(level: int, score: float, *, needs_clarification: bool = False) -> TurnEvaluation:
    return TurnEvaluation(
        interview_id=IID,
        segment_id=uuid4(),
        topic_id=uuid4(),
        ladder_id=uuid4(),
        level=level,
        correctness=score,
        depth=score,
        specificity=score,
        needs_clarification=needs_clarification,
        action=LadderAction.CLIMB if score >= 0.7 else LadderAction.HOLD,
    )


def _line(deepest: int | None, scored: int = 2) -> LineGrade:
    return LineGrade(
        interview_id=IID,
        topic_id=uuid4(),
        ladder_id=uuid4(),
        deepest_level=deepest,
        scored_answers=scored,
    )


def _topic(
    level: int | None, grade: Grade, confidence: Confidence = Confidence.MEDIUM, **kw: object
) -> TopicGrade:
    return TopicGrade(
        interview_id=IID,
        topic_id=kw.pop("topic_id", uuid4()),  # type: ignore[arg-type]
        topic_name=str(kw.pop("topic_name", "T")),
        level=level,
        grade=grade,
        confidence=confidence,
        **kw,  # type: ignore[arg-type]
    )


def test_line_grade_deepest_level_and_evidence() -> None:
    evs = [_eval(2, 0.8), _eval(3, 0.7), _eval(4, 0.4), _eval(4, 0.9, needs_clarification=True)]
    lg = line_grade_from_evaluations(
        evs, interview_id=IID, topic_id=uuid4(), ladder_id=uuid4(), ladder_title="t"
    )
    assert lg.deepest_level == 3
    assert lg.per_level_scores == {2: 0.8, 3: 0.7, 4: 0.4}
    assert lg.scored_answers == 3
    assert set(lg.evidence_segment_ids) == {evs[0].segment_id, evs[1].segment_id}


def test_line_grade_probe_level_does_not_count_as_depth() -> None:
    evs = [_eval(4, 0.9), _eval(5, 0.9)]
    lg = line_grade_from_evaluations(evs, interview_id=IID, topic_id=uuid4(), ladder_id=uuid4())
    assert lg.deepest_level == 4
    assert lg.per_level_scores[5] == 0.9


def test_roll_up_highest_level_and_disagreement_lowering() -> None:
    assert roll_up_topic([_line(4), _line(3)]) == (4, Grade.ADVANCED)
    assert roll_up_topic([_line(4), _line(2)]) == (3, Grade.HIGH_INTERMEDIATE)
    assert roll_up_topic([_line(2)]) == (2, Grade.INTERMEDIATE)
    assert roll_up_topic([_line(1), _line(3)]) == (2, Grade.INTERMEDIATE)


def test_roll_up_not_enough_evidence_below_two_scored_answers() -> None:
    assert roll_up_topic([_line(4, scored=1)]) == (None, Grade.NOT_ENOUGH_EVIDENCE)
    assert roll_up_topic([]) == (None, Grade.NOT_ENOUGH_EVIDENCE)
    assert roll_up_topic([_line(None, scored=3)]) == (1, Grade.BEGINNER)


def test_confidence_levels() -> None:
    agreeing = [_line(3), _line(4)]
    assert confidence_for(agreeing, post_agrees=True) is Confidence.HIGH
    assert confidence_for(agreeing, post_agrees=False) is Confidence.MEDIUM
    assert confidence_for([_line(1), _line(4)], post_agrees=True) is Confidence.MEDIUM
    assert confidence_for([_line(3)], post_agrees=None) is Confidence.LOW


def test_merge_live_and_post_disagreement_and_bump() -> None:
    tid = uuid4()
    live = _topic(4, Grade.ADVANCED, Confidence.MEDIUM, topic_id=tid)
    post_far = _topic(2, Grade.INTERMEDIATE, topic_id=tid, narrative="post says intermediate")
    merged = merge_live_and_post(live, post_far)
    assert merged.disagreement is True
    assert merged.confidence is Confidence.LOW
    assert merged.grade is Grade.INTERMEDIATE
    assert merged.narrative == "post says intermediate"
    post_same = _topic(4, Grade.ADVANCED, topic_id=tid)
    agreed = merge_live_and_post(live, post_same)
    assert agreed.disagreement is False
    assert agreed.confidence is Confidence.HIGH
    post_near = _topic(3, Grade.HIGH_INTERMEDIATE, topic_id=tid)
    near = merge_live_and_post(live, post_near)
    assert near.disagreement is False and near.confidence is Confidence.MEDIUM


def test_band_fit_at_below_above_and_undetermined() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    must = {a, b, c}
    at = [
        _topic(4, Grade.ADVANCED, topic_id=a),
        _topic(3, Grade.HIGH_INTERMEDIATE, topic_id=b),
        _topic(2, Grade.INTERMEDIATE, topic_id=c),
        _topic(1, Grade.BEGINNER),  # optional topic is ignored
    ]
    assert band_fit_for(at, must)[0] is BandFit.AT_BAND
    below = [
        _topic(1, Grade.BEGINNER, topic_id=a),
        _topic(2, Grade.INTERMEDIATE, topic_id=b),
        _topic(4, Grade.ADVANCED, topic_id=c),
    ]
    assert band_fit_for(below, must)[0] is BandFit.BELOW_BAND
    above = [_topic(4, Grade.ADVANCED, topic_id=t) for t in must]
    assert band_fit_for(above, must, [True, True, False])[0] is BandFit.ABOVE_BAND
    assert band_fit_for(above, must, [False, False])[0] is BandFit.AT_BAND, (
        "weak probes keep it at band"
    )
    assert band_fit_for(above, must, [])[0] is BandFit.AT_BAND, "no probes means no above-band call"
    thin = [_topic(None, Grade.NOT_ENOUGH_EVIDENCE, topic_id=a)]
    fit, rationale = band_fit_for(thin, must)
    assert fit is BandFit.UNDETERMINED and rationale


def test_topic_grade_from_lines_collects_evidence() -> None:
    l1 = _line(3)
    l1.evidence_segment_ids = [uuid4()]
    l2 = _line(4)
    l2.evidence_segment_ids = [uuid4(), l1.evidence_segment_ids[0]]
    tg = topic_grade_from_lines([l1, l2], interview_id=IID, topic_id=uuid4(), topic_name="DS")
    assert tg.grade is Grade.ADVANCED
    assert len(tg.evidence_segment_ids) == 2
    assert tg.confidence is Confidence.MEDIUM


def _segments(n: int) -> list[TranscriptSegment]:
    out = []
    for i in range(n):
        speaker = Speaker.AGENT if i % 2 == 0 else Speaker.CANDIDATE
        out.append(
            TranscriptSegment(
                interview_id=IID,
                speaker=speaker,
                text=f"turn {i}: "
                + (
                    "question?"
                    if speaker is Speaker.AGENT
                    else "a detailed answer with specifics " * 3
                ),
                start_ms=i * 1000,
                end_ms=i * 1000 + 900,
            )
        )
    return out


async def test_grade_topic_on_mock_produces_lines_and_evidence(llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    grader = PostInterviewGrader(settings=settings)
    segments = _segments(8)
    ladders = [
        {"id": str(uuid4()), "title": "DS: consistency", "seed_question": "q1?"},
        {"id": str(uuid4()), "title": "DS: partitioning", "seed_question": "q2?"},
    ]
    lines, topic = await grader.grade_topic(
        interview_id=IID,
        topic_id=uuid4(),
        topic_name="Distributed systems",
        band=ExperienceBand.TECH_LEAD,
        ladders=ladders,
        segments=segments,
        llm=llm,
    )
    assert len(lines) == 2
    assert {str(lg.ladder_id) for lg in lines} == {lad["id"] for lad in ladders}
    seg_ids = {s.id for s in segments}
    assert all(set(lg.evidence_segment_ids) <= seg_ids for lg in lines)
    assert all(lg.source == "post" for lg in lines)
    assert topic.source == "post"
    assert topic.grade is not Grade.NOT_ENOUGH_EVIDENCE
    assert topic.narrative
    request = llm.requests[-1]
    assert request.metadata["purpose"] == "topic_grading"
    assert request.model == settings.llm_grading_model
    assert "[2] candidate:" in request.system


async def test_grade_topic_maps_bad_numbers_defensively(llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    llm.script_structured(
        TopicGradeOutput(
            lines=[
                LineGradeOutput(
                    ladder_number=9,
                    deepest_level=7,
                    per_level_scores={"level 2": 0.8, "x": 0.1},
                    evidence_segment_numbers=[99, 2],
                ),
            ],
            strengths=["clear"],
            gaps=[],
            narrative="n",
        )
    )
    grader = PostInterviewGrader(settings=settings)
    segments = _segments(4)
    lines, _ = await grader.grade_topic(
        interview_id=IID,
        topic_id=uuid4(),
        topic_name="T",
        band=ExperienceBand.TECH_LEAD,
        ladders=[{"id": "not-a-uuid", "title": "only line", "seed_question": "q?"}],
        segments=segments,
        llm=llm,
    )
    assert len(lines) == 1
    assert lines[0].deepest_level == 2, "invalid deepest level is derived from the scores"
    assert lines[0].per_level_scores == {2: 0.8}
    assert lines[0].evidence_segment_ids == [segments[1].id]


async def test_synthesise_report_merges_and_records_model_json(llm: MockLLM, settings) -> None:  # type: ignore[no-untyped-def]
    a, b = uuid4(), uuid4()
    live = [
        _topic(4, Grade.ADVANCED, topic_id=a, topic_name="A"),
        _topic(2, Grade.INTERMEDIATE, topic_id=b, topic_name="B"),
    ]
    post = [
        _topic(4, Grade.ADVANCED, topic_id=a, topic_name="A", source="post"),
        _topic(4, Grade.ADVANCED, topic_id=b, topic_name="B", source="post"),
    ]
    grader = PostInterviewGrader(
        settings=settings, must_cover_ids={a, b}, next_band_probe_results=[True]
    )
    report = await grader.synthesise_report(
        interview_id=IID,
        band=ExperienceBand.TECH_LEAD,
        live_topic_grades=live,
        post_topic_grades=post,
        line_grades=[],
        llm=llm,
    )
    by_name = {t.topic_name: t for t in report.topic_grades}
    assert by_name["A"].disagreement is False and by_name["A"].confidence is Confidence.HIGH
    assert by_name["B"].disagreement is True and by_name["B"].confidence is Confidence.LOW
    assert report.band_fit is BandFit.AT_BAND or report.band_fit is BandFit.ABOVE_BAND
    assert report.summary and report.next_steps and report.band_fit_rationale
    assert report.model_json["synthesis"]["summary"] == report.summary
    assert report.model_json["prompt_version"]


async def test_non_answers_without_levels_are_not_enough_evidence() -> None:
    """No level and no per-level scores must not be counted as scored answers."""
    iid, tid = uuid4(), uuid4()
    segs = [
        TranscriptSegment(
            interview_id=iid, speaker=sp, text=t, start_ms=i * 1000, end_ms=i * 1000 + 900
        )
        for i, (sp, t) in enumerate(
            [
                (Speaker.AGENT, "When would you use a queue?"),
                (Speaker.CANDIDATE, "Sorry, can you repeat that?"),
                (Speaker.AGENT, "When would you use a queue?"),
                (Speaker.CANDIDATE, "I am not sure."),
            ]
        )
    ]
    llm = MockLLM()
    llm.script_structured(TopicGradeOutput(lines=[LineGradeOutput(ladder_number=1)]))
    _, topic = await PostInterviewGrader().grade_topic(
        interview_id=iid,
        topic_id=tid,
        topic_name="Messaging",
        band=ExperienceBand.SOFTWARE_ENGINEER,
        ladders=[{"title": "Queues", "seed_question": "When would you use a queue?"}],
        segments=segs,
        llm=llm,
    )
    assert topic.grade is Grade.NOT_ENOUGH_EVIDENCE
