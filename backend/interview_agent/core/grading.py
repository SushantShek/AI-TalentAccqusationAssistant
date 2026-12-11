"""Line, topic and band-fit grading (design doc sections 6 and 8).

Pure helpers turn turn evaluations into line grades, roll lines up into topic grades,
compute confidence, merge live and post-interview grades and decide band fit. The
:class:`PostInterviewGrader` re-grades each topic from the transcript with one structured
call on the grading model, without seeing the live scores, and synthesises the report.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

import structlog
from pydantic import BaseModel, Field

from interview_agent.config import Settings, get_settings
from interview_agent.core.levels import (
    GOOD_ANSWER_THRESHOLD,
    GRADE_LABELS,
    MAX_LADDER_LEVEL,
    MIN_SCORED_ANSWERS_FOR_GRADE,
    Confidence,
    ExperienceBand,
    Grade,
    band_profile,
    grade_for_level,
)
from interview_agent.core.models import (
    BandFit,
    GradeSource,
    LineGrade,
    Report,
    ReportStatus,
    Speaker,
    TopicGrade,
    TranscriptSegment,
    TurnEvaluation,
)
from interview_agent.prompts import PROMPT_VERSION, render
from interview_agent.providers.base import LLMMessage, LLMProvider, LLMRequest

log = structlog.get_logger(__name__)

_GRADE_RANK: dict[Grade, int] = {
    Grade.BEGINNER: 1,
    Grade.INTERMEDIATE: 2,
    Grade.HIGH_INTERMEDIATE: 3,
    Grade.ADVANCED: 4,
}


# --------------------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------------------


def line_grade_from_evaluations(
    evaluations: Sequence[TurnEvaluation],
    *,
    interview_id: UUID,
    topic_id: UUID,
    ladder_id: UUID,
    ladder_title: str = "",
    source: GradeSource = "live",
) -> LineGrade:
    """Deepest level with composite >= 0.60, per-level best scores and evidence spans."""
    per_level: dict[int, float] = {}
    scored = 0
    for ev in evaluations:
        if ev.needs_clarification:
            continue
        if ev.level <= MAX_LADDER_LEVEL:
            scored += 1
        per_level[ev.level] = max(per_level.get(ev.level, 0.0), ev.composite)
    good_levels = [
        lvl
        for lvl, s in per_level.items()
        if lvl <= MAX_LADDER_LEVEL and s >= GOOD_ANSWER_THRESHOLD
    ]
    deepest = max(good_levels) if good_levels else None
    evidence = [
        ev.segment_id
        for ev in evaluations
        if not ev.needs_clarification and ev.composite >= GOOD_ANSWER_THRESHOLD
    ]
    if not evidence:
        evidence = [ev.segment_id for ev in evaluations if not ev.needs_clarification]
    notes = "; ".join(n for n in (ev.notes for ev in evaluations) if n)[:500]
    return LineGrade(
        interview_id=interview_id,
        topic_id=topic_id,
        ladder_id=ladder_id,
        ladder_title=ladder_title,
        deepest_level=deepest,
        per_level_scores=dict(sorted(per_level.items())),
        evidence_segment_ids=list(dict.fromkeys(evidence)),
        scored_answers=scored,
        notes=notes,
        source=source,
    )


def roll_up_topic(line_grades: Sequence[LineGrade]) -> tuple[int | None, Grade]:
    """Highest level reached well, lowered one step when lines disagree by >= 2 levels.

    Fewer than two scored answers across the lines means *Not enough evidence*.
    """
    total_scored = sum(lg.scored_answers for lg in line_grades)
    if total_scored < MIN_SCORED_ANSWERS_FOR_GRADE:
        return None, Grade.NOT_ENOUGH_EVIDENCE
    levels = [lg.deepest_level for lg in line_grades if lg.deepest_level is not None]
    if not levels:
        # Answers were scored but none reached the good-answer bar: the floor is Beginner.
        return 1, Grade.BEGINNER
    level = max(levels)
    if len(levels) >= 2 and max(levels) - min(levels) >= 2:
        level = max(1, level - 1)
    return level, grade_for_level(level)


def lines_agree(line_grades: Sequence[LineGrade]) -> bool:
    """Two or more scored lines whose deepest levels are within one step of each other."""
    levels = [
        lg.deepest_level
        for lg in line_grades
        if lg.deepest_level is not None and lg.scored_answers > 0
    ]
    return len(levels) >= 2 and max(levels) - min(levels) <= 1


def confidence_for(
    line_grades: Sequence[LineGrade], *, post_agrees: bool | None = None
) -> Confidence:
    """High when lines agree and the post grader agrees; medium when one holds; else low."""
    holds = int(lines_agree(line_grades)) + int(bool(post_agrees))
    if holds >= 2:
        return Confidence.HIGH
    if holds == 1:
        return Confidence.MEDIUM
    return Confidence.LOW


def topic_grade_from_lines(
    line_grades: Sequence[LineGrade],
    *,
    interview_id: UUID,
    topic_id: UUID,
    topic_name: str,
    source: GradeSource = "live",
    strengths: Sequence[str] = (),
    gaps: Sequence[str] = (),
    narrative: str = "",
    post_agrees: bool | None = None,
) -> TopicGrade:
    level, grade = roll_up_topic(line_grades)
    evidence: list[UUID] = []
    for lg in line_grades:
        evidence.extend(lg.evidence_segment_ids)
    return TopicGrade(
        interview_id=interview_id,
        topic_id=topic_id,
        topic_name=topic_name,
        level=level,
        grade=grade,
        confidence=confidence_for(line_grades, post_agrees=post_agrees),
        strengths=list(strengths),
        gaps=list(gaps),
        narrative=narrative,
        evidence_segment_ids=list(dict.fromkeys(evidence)),
        source=source,
    )


def _bump(c: Confidence) -> Confidence:
    return {Confidence.LOW: Confidence.MEDIUM, Confidence.MEDIUM: Confidence.HIGH}.get(c, c)


def merge_live_and_post(live: TopicGrade, post: TopicGrade) -> TopicGrade:
    """Combine the live and post-interview grades of one topic.

    A difference of more than one step flags *Disagreement* and sets confidence low. An
    exact agreement raises the live confidence one step (post grader agrees). The post
    grade, written from the full transcript, carries the level, narrative, strengths and
    gaps; evidence is the union of both.
    """
    evidence = list(dict.fromkeys([*live.evidence_segment_ids, *post.evidence_segment_ids]))
    base = post if post.level is not None else live
    disagreement = False
    confidence = live.confidence
    if live.level is not None and post.level is not None:
        diff = abs(live.level - post.level)
        if diff > 1:
            disagreement = True
            confidence = Confidence.LOW
        elif diff == 0:
            confidence = _bump(live.confidence)
    elif live.level is None and post.level is None:
        confidence = Confidence.LOW
    else:
        confidence = Confidence.LOW
    return TopicGrade(
        interview_id=live.interview_id,
        topic_id=live.topic_id,
        topic_name=live.topic_name or post.topic_name,
        level=base.level,
        grade=base.grade,
        confidence=confidence,
        disagreement=disagreement,
        strengths=list(post.strengths or live.strengths),
        gaps=list(post.gaps or live.gaps),
        narrative=post.narrative or live.narrative,
        evidence_segment_ids=evidence,
        source="post",
    )


def band_fit_for(
    topic_grades: Sequence[TopicGrade],
    must_cover_ids: Iterable[UUID] | None,
    next_band_probe_results: Sequence[bool] = (),
) -> tuple[BandFit, str]:
    """Band fit from the must-cover topic grades and the next-band probe results.

    At band: most must-cover topics High Intermediate or Advanced. Below band: most are
    Beginner or Intermediate. Above band: Advanced across must-cover topics and strong on
    the next band's probes (a majority of probes handled well).
    """
    ids = set(must_cover_ids) if must_cover_ids is not None else None
    graded = [
        tg for tg in topic_grades if tg.grade in _GRADE_RANK and (ids is None or tg.topic_id in ids)
    ]
    if not graded:
        return BandFit.UNDETERMINED, "No must-cover topic has enough evidence for a grade."
    # A band-fit call needs most of the must-cover topics to have been assessed; otherwise
    # the report says so rather than extrapolating from the few that were reached.
    if ids is not None and len(graded) * 2 < len(ids):
        graded_ids = {tg.topic_id for tg in graded}
        missing = sorted(
            tg.topic_name
            for tg in topic_grades
            if tg.topic_id in ids and tg.topic_id not in graded_ids
        )
        unreached = len(ids) - len(graded) - len(missing)
        notes = []
        if missing:
            notes.append(f"not enough evidence on {', '.join(missing)}")
        if unreached > 0:
            notes.append(f"{unreached} not reached")
        detail = f" ({'; '.join(notes)})" if notes else ""
        return (
            BandFit.UNDETERMINED,
            f"Only {len(graded)} of {len(ids)} must-cover topics could be graded{detail}. "
            "Not enough coverage for a band-fit call.",
        )
    high = sum(1 for tg in graded if _GRADE_RANK[tg.grade] >= 3)
    low = len(graded) - high
    all_advanced = all(tg.grade is Grade.ADVANCED for tg in graded)
    probes = list(next_band_probe_results)
    probes_strong = bool(probes) and sum(probes) * 2 > len(probes)
    names = ", ".join(sorted(f"{tg.topic_name} ({GRADE_LABELS[tg.grade]})" for tg in graded))
    if all_advanced and probes_strong:
        return (
            BandFit.ABOVE_BAND,
            f"Advanced on every must-cover topic ({names}) and handled {sum(probes)} of "
            f"{len(probes)} next-band probes well.",
        )
    if high > low:
        probe_note = (
            f" Next-band probes: {sum(probes)} of {len(probes)} handled well." if probes else ""
        )
        return (
            BandFit.AT_BAND,
            f"{high} of {len(graded)} must-cover topics at High Intermediate or Advanced "
            f"({names}).{probe_note}",
        )
    if low > high:
        return (
            BandFit.BELOW_BAND,
            f"{low} of {len(graded)} must-cover topics at Beginner or Intermediate ({names}).",
        )
    return (
        BandFit.UNDETERMINED,
        f"Must-cover topics split evenly between the bands ({names}); reviewer judgement needed.",
    )


# --------------------------------------------------------------------------------------
# Post-interview grader
# --------------------------------------------------------------------------------------


class LineGradeOutput(BaseModel):
    ladder_number: int = Field(description="1-based number of the line of questioning")
    deepest_level: int | None = Field(
        default=None, description="Deepest level (1-4) handled well, or null"
    )
    per_level_scores: dict[str, float] = Field(
        default_factory=dict, description="Level number -> 0-1 score for levels attempted"
    )
    evidence_segment_numbers: list[int] = Field(
        default_factory=list, description="Transcript segment numbers that justify the grade"
    )
    notes: str = ""


class TopicGradeOutput(BaseModel):
    """Verbatim structure returned by the grading model for one topic."""

    lines: list[LineGradeOutput] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    narrative: str = ""


class ReportSynthesisOutput(BaseModel):
    summary: str = ""
    band_fit_rationale: str = ""
    next_steps: str = ""


class PostInterviewGrader:
    """Implements :class:`interview_agent.core.interfaces.Grader`.

    ``must_cover_ids`` and ``next_band_probe_results`` give the band-fit computation its
    inputs; both can also be passed to :meth:`synthesise_report` per call.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        must_cover_ids: Iterable[UUID] | None = None,
        next_band_probe_results: Sequence[bool] = (),
    ) -> None:
        self._settings = settings or get_settings()
        self._must_cover_ids = set(must_cover_ids) if must_cover_ids is not None else None
        self._probe_results = list(next_band_probe_results)
        #: Verbatim model output per topic id, kept for ``Report.model_json``.
        self.raw_topic_outputs: dict[str, dict[str, Any]] = {}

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
    ) -> tuple[list[LineGrade], TopicGrade]:
        ladder_lines = (
            "\n".join(
                f"{i + 1}. {lad.get('title', 'Line ' + str(i + 1))}: {lad.get('seed_question', '')}"
                for i, lad in enumerate(ladders)
            )
            or "1. (single line of questioning)"
        )
        transcript = (
            "\n".join(
                f"[{i + 1}] {seg.speaker.value}: {seg.text}" for i, seg in enumerate(segments)
            )
            or "(no transcript for this topic)"
        )
        candidate_numbers = [
            str(i + 1) for i, seg in enumerate(segments) if seg.speaker is Speaker.CANDIDATE
        ]
        system = render(
            "topic_grading",
            band=band,
            topic=topic_name,
            ladders=ladder_lines,
            transcript=transcript,
        )
        request = LLMRequest(
            model=self._settings.llm_grading_model,
            system=system,
            messages=[LLMMessage(role="user", content=f"Grade the topic: {topic_name}.")],
            # Per-level scores for every ladder plus evidence and narrative; a cut-off JSON
            # cannot be parsed, so leave ample room (observed: >1200 tokens on three ladders).
            max_tokens=4000,
            temperature=0.0,
            cache_system=False,
            metadata={
                "purpose": "topic_grading",
                "prompt_version": PROMPT_VERSION,
                "topic": topic_name,
                "ladder_count": str(max(1, len(ladders))),
                "candidate_segment_numbers": ",".join(candidate_numbers),
                "segment_count": str(len(segments)),
            },
        )
        output = await llm.structured(request, TopicGradeOutput)
        self.raw_topic_outputs[str(topic_id)] = output.model_dump()

        line_grades = self._line_grades_from_output(
            output,
            interview_id=interview_id,
            topic_id=topic_id,
            ladders=ladders,
            segments=segments,
        )
        topic_grade = topic_grade_from_lines(
            line_grades,
            interview_id=interview_id,
            topic_id=topic_id,
            topic_name=topic_name,
            source="post",
            strengths=[s for s in output.strengths if s.strip()],
            gaps=[g for g in output.gaps if g.strip()],
            narrative=output.narrative.strip(),
        )
        log.info(
            "grading.topic_graded",
            interview_id=str(interview_id),
            topic_id=str(topic_id),
            grade=topic_grade.grade.value,
        )
        return line_grades, topic_grade

    def _line_grades_from_output(
        self,
        output: TopicGradeOutput,
        *,
        interview_id: UUID,
        topic_id: UUID,
        ladders: list[dict[str, str]],
        segments: list[TranscriptSegment],
    ) -> list[LineGrade]:
        candidate_ids = [s.id for s in segments if s.speaker is Speaker.CANDIDATE]
        answers_total = len(candidate_ids)
        ladder_ids: list[UUID] = []
        for i, lad in enumerate(ladders):
            try:
                ladder_ids.append(UUID(str(lad.get("id", ""))))
            except ValueError:
                ladder_ids.append(UUID(int=(hash((str(topic_id), i)) & ((1 << 128) - 1))))
        if not ladder_ids:
            ladder_ids = [UUID(int=(hash(str(topic_id)) & ((1 << 128) - 1)))]
        used: set[int] = set()
        grades: list[LineGrade] = []
        # Across all lines the model cannot have scored more answers than the candidate gave.
        remaining_answers = answers_total
        for line in output.lines:
            number = line.ladder_number - 1
            if not (0 <= number < len(ladder_ids)) or number in used:
                number = next((i for i in range(len(ladder_ids)) if i not in used), -1)
            if number < 0:
                break
            used.add(number)
            per_level: dict[int, float] = {}
            for key, value in line.per_level_scores.items():
                try:
                    lvl = int(re.sub(r"[^0-9]", "", str(key)) or "0")
                except ValueError:
                    continue
                if 1 <= lvl <= 5:
                    per_level[lvl] = max(0.0, min(1.0, float(value)))
            deepest = line.deepest_level
            if deepest is not None and not (1 <= deepest <= MAX_LADDER_LEVEL):
                deepest = None
            if deepest is None:
                good = [
                    lvl for lvl, s in per_level.items() if lvl <= 4 and s >= GOOD_ANSWER_THRESHOLD
                ]
                deepest = max(good) if good else None
            evidence: list[UUID] = []
            for n in line.evidence_segment_numbers:
                if 1 <= n <= len(segments):
                    evidence.append(segments[n - 1].id)
            if not evidence:
                evidence = candidate_ids
            scored = max(len([lvl for lvl in per_level if lvl <= 4]), 0)
            # Only infer a count when the model asserted a level without per-level scores.
            # No level and no scores means nothing was scorable (e.g. "I am not sure"), so
            # it must not be counted toward the two-answer minimum.
            if scored == 0 and answers_total and deepest is not None:
                scored = max(1, answers_total // max(1, len(ladder_ids)))
            # The model cannot have scored more answers than the candidate gave on this
            # topic; with no candidate answers there is no level to report.
            scored = min(scored, remaining_answers)
            remaining_answers -= scored
            if scored == 0:
                deepest = None
            grades.append(
                LineGrade(
                    interview_id=interview_id,
                    topic_id=topic_id,
                    ladder_id=ladder_ids[number],
                    ladder_title=str(ladders[number].get("title", ""))
                    if number < len(ladders)
                    else "",
                    deepest_level=deepest,
                    per_level_scores=dict(sorted(per_level.items())),
                    evidence_segment_ids=list(dict.fromkeys(evidence)),
                    scored_answers=scored,
                    notes=line.notes.strip(),
                    source="post",
                )
            )
        if not grades:
            grades.append(
                LineGrade(
                    interview_id=interview_id,
                    topic_id=topic_id,
                    ladder_id=ladder_ids[0],
                    ladder_title=str(ladders[0].get("title", "")) if ladders else "",
                    deepest_level=None,
                    evidence_segment_ids=candidate_ids,
                    scored_answers=answers_total,
                    notes="grader returned no line grades",
                    source="post",
                )
            )
        return grades

    async def synthesise_report(
        self,
        *,
        interview_id: UUID,
        band: ExperienceBand,
        live_topic_grades: list[TopicGrade],
        post_topic_grades: list[TopicGrade],
        line_grades: list[LineGrade],
        llm: LLMProvider,
        must_cover_ids: Iterable[UUID] | None = None,
        next_band_probe_results: Sequence[bool] | None = None,
    ) -> Report:
        must_ids = set(must_cover_ids) if must_cover_ids is not None else self._must_cover_ids
        probes = (
            list(next_band_probe_results)
            if next_band_probe_results is not None
            else self._probe_results
        )
        merged = merge_topic_grades(live_topic_grades, post_topic_grades)
        fit, rationale = band_fit_for(merged, must_ids, probes)
        topic_lines = (
            "\n".join(
                f"- {tg.topic_name}: {GRADE_LABELS[tg.grade]}"
                + (f" (level {tg.level})" if tg.level else "")
                + f", confidence {tg.confidence.value}"
                + (", DISAGREEMENT between live and post grading" if tg.disagreement else "")
                + (f"; strengths: {'; '.join(tg.strengths)}" if tg.strengths else "")
                + (f"; gaps: {'; '.join(tg.gaps)}" if tg.gaps else "")
                for tg in merged
            )
            or "- (no topics graded)"
        )
        system = render(
            "report_synthesis",
            band=band,
            topic_lines=topic_lines,
            band_fit=f"{fit.value}: {rationale}",
        )
        request = LLMRequest(
            model=self._settings.llm_grading_model,
            system=system,
            messages=[LLMMessage(role="user", content="Write the report summary.")],
            max_tokens=2000,
            temperature=0.2,
            cache_system=False,
            metadata={
                "purpose": "report_synthesis",
                "prompt_version": PROMPT_VERSION,
                "band_fit": fit.value,
            },
        )
        output = await llm.structured(request, ReportSynthesisOutput)
        summary = output.summary.strip() or _default_summary(band, merged)
        next_steps = output.next_steps.strip() or _default_next_steps(merged)
        model_rationale = output.band_fit_rationale.strip()
        # When coverage was too thin for a band-fit call, the computed sentence stands alone;
        # a model sentence about band fit would overclaim.
        if fit is BandFit.UNDETERMINED:
            model_rationale = ""
        report = Report(
            interview_id=interview_id,
            status=ReportStatus.DRAFT,
            band=band,
            summary=summary,
            band_fit=fit,
            band_fit_rationale=rationale
            if not model_rationale
            else f"{rationale} {model_rationale}",
            topic_grades=merged,
            line_grades=list(line_grades),
            next_steps=next_steps,
            model_json={
                "prompt_version": PROMPT_VERSION,
                "grading_model": self._settings.llm_grading_model,
                "topics": self.raw_topic_outputs,
                "synthesis": output.model_dump(),
                "band_fit": {"value": fit.value, "rationale": rationale, "probes": probes},
            },
        )
        log.info(
            "grading.report_synthesised",
            interview_id=str(interview_id),
            band_fit=fit.value,
            topics=len(merged),
        )
        return report


def merge_topic_grades(live: Sequence[TopicGrade], post: Sequence[TopicGrade]) -> list[TopicGrade]:
    """Pair live and post grades by topic id; unpaired grades pass through."""
    post_by_topic = {tg.topic_id: tg for tg in post}
    merged: list[TopicGrade] = []
    seen: set[UUID] = set()
    for lg in live:
        seen.add(lg.topic_id)
        pg = post_by_topic.get(lg.topic_id)
        merged.append(merge_live_and_post(lg, pg) if pg else lg)
    for pg in post:
        if pg.topic_id not in seen:
            merged.append(pg)
    return merged


def _default_summary(band: ExperienceBand, grades: Sequence[TopicGrade]) -> str:
    title = band_profile(band).title
    graded = [g for g in grades if g.grade in _GRADE_RANK]
    if not graded:
        return f"Not enough scored answers to summarise this {title} interview."
    best = max(graded, key=lambda g: _GRADE_RANK[g.grade])
    worst = min(graded, key=lambda g: _GRADE_RANK[g.grade])
    return (
        f"Across {len(graded)} graded topics for a {title} role the candidate was strongest on "
        f"{best.topic_name} ({GRADE_LABELS[best.grade]}) and weakest on {worst.topic_name} "
        f"({GRADE_LABELS[worst.grade]})."
    )


def _default_next_steps(grades: Sequence[TopicGrade]) -> str:
    weak = [g.topic_name for g in grades if g.grade in (Grade.BEGINNER, Grade.INTERMEDIATE)]
    thin = [g.topic_name for g in grades if g.grade is Grade.NOT_ENOUGH_EVIDENCE]
    parts: list[str] = []
    if weak:
        parts.append(f"A follow-up conversation should revisit: {', '.join(weak)}.")
    if thin:
        parts.append(f"Not enough evidence was gathered on: {', '.join(thin)}.")
    if not parts:
        parts.append("Proceed to the next stage of the process.")
    return " ".join(parts)
