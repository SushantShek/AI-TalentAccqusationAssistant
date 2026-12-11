"""Worker tasks (design doc section 14).

Every task is registered with :func:`interview_agent.providers.workflow.inprocess.register_task`
so the in-process runner executes the same coroutine in tests and dev, and wrapped as a
Celery task of the same name for production. Tasks take and return JSON-safe dicts, are
idempotent and keyed by interview id.

The engine (planner, grader, parsers) is imported lazily through the ``load_*`` seams so
tests can replace it with fakes and the API starts before the engine package is complete.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from uuid import UUID, uuid4

from interview_agent.config import get_settings
from interview_agent.core.interfaces import Grader, Planner
from interview_agent.core.levels import (
    GOOD_ANSWER_THRESHOLD,
    MIN_SCORED_ANSWERS_FOR_GRADE,
    Confidence,
    ExperienceBand,
    Grade,
    band_mismatch,
    grade_for_level,
)
from interview_agent.core.models import (
    AuditEvent,
    InterviewState,
    LineGrade,
    Region,
    Report,
    ReportStatus,
    ResumeProfile,
    Speaker,
    Topic,
    TopicGrade,
    TranscriptSegment,
    utcnow,
)
from interview_agent.db.audit import append_event
from interview_agent.db.models import TurnEvaluationRow
from interview_agent.db.repositories.candidates import CandidateRepository, row_to_profile
from interview_agent.db.repositories.grading import (
    GradingRepository,
    row_to_line_grade,
    row_to_topic_grade,
)
from interview_agent.db.repositories.idv import IdvRepository
from interview_agent.db.repositories.interviews import InterviewRepository, row_to_segment
from interview_agent.db.repositories.requisitions import RequisitionRepository, row_to_requisition
from interview_agent.db.repositories.topic_sheets import TopicSheetRepository, row_to_sheet
from interview_agent.db.session import dispose_engines, session_scope
from interview_agent.providers.base import LLMProvider, ObjectStore
from interview_agent.providers.registry import default_llm, default_object_store
from interview_agent.providers.workflow.inprocess import TASK_REGISTRY, register_task, run_task

log = logging.getLogger(__name__)

WORKER_ACTOR = "service:worker"

TopicSheetParser = Callable[[bytes, str], list[Topic] | Awaitable[list[Topic]]]
ResumeParser = Callable[..., Awaitable[ResumeProfile]]


# ---- engine seams (monkeypatched in tests) ---------------------------------------------------


def load_topic_sheet_parser() -> TopicSheetParser:
    from interview_agent.core.parsers.topic_sheet import parse_topic_sheet

    return parse_topic_sheet


def load_resume_parser() -> ResumeParser:
    from interview_agent.core.parsers.resume import parse_resume

    return parse_resume


def load_planner() -> Planner:
    from interview_agent.core.planner import TopicPlanner

    return TopicPlanner()


def load_grader() -> Grader:
    from interview_agent.core.grading import PostInterviewGrader

    return PostInterviewGrader()


def object_store() -> ObjectStore:
    return default_object_store()


def llm() -> LLMProvider:
    return default_llm()


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _source_format(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext if ext in {"csv", "json", "docx"} else "manual"


async def _audit(
    session: Any,
    action: str,
    *,
    resource_type: str,
    resource_id: str,
    region: str | None,
    details: dict[str, Any],
) -> None:
    await append_event(
        session,
        AuditEvent(
            occurred_at=utcnow(),
            actor_id=WORKER_ACTOR,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            region=Region(region) if region in {r.value for r in Region} else None,
            details=details,
        ),
    )


# ---- pre-interview ----------------------------------------------------------------------------


@register_task("topic_sheet.parse")
async def topic_sheet_parse(payload: dict[str, Any]) -> dict[str, Any]:
    requisition_id = UUID(payload["requisition_id"])
    sheet_id = UUID(payload["sheet_id"]) if payload.get("sheet_id") else uuid4()
    bucket = payload.get("bucket") or get_settings().s3_uploads_bucket
    filename = str(payload.get("filename") or "topic-sheet.csv")
    async with session_scope() as session:
        sheets = TopicSheetRepository(session)
        existing = await sheets.get(sheet_id)
        if existing is not None:  # idempotent re-run
            return {
                "topic_sheet_id": str(existing.id),
                "version": existing.version,
                "topics": len(existing.topics),
            }
        requisition = await RequisitionRepository(session).get(requisition_id)
        if requisition is None:
            raise ValueError(f"requisition {requisition_id} not found")
        data = await object_store().get(bucket, payload["file_key"])
        topics: list[Topic] = await _maybe_await(load_topic_sheet_parser()(data, filename))
        if not topics:
            raise ValueError("topic sheet has no topics")
        row = await sheets.create_version(
            requisition,
            topics,
            source_file_key=payload["file_key"],
            source_format=_source_format(filename),
            sheet_id=sheet_id,
        )
        await _audit(
            session,
            "topic_sheet.parse",
            resource_type="requisition",
            resource_id=str(requisition_id),
            region=requisition.region,
            details={"sheet_id": str(row.id), "version": row.version, "topics": len(topics)},
        )
        return {"topic_sheet_id": str(row.id), "version": row.version, "topics": len(topics)}


@register_task("resume.parse")
async def resume_parse(payload: dict[str, Any]) -> dict[str, Any]:
    candidate_id = UUID(payload["candidate_id"])
    bucket = payload.get("bucket") or get_settings().s3_uploads_bucket
    filename = str(payload.get("filename") or "resume.pdf")
    async with session_scope() as session:
        candidates = CandidateRepository(session)
        candidate = await candidates.get(candidate_id)
        if candidate is None:
            raise ValueError(f"candidate {candidate_id} not found")
        data = await object_store().get(bucket, payload["file_key"])
        profile = await load_resume_parser()(data, filename, candidate_id=candidate_id, llm=llm())
        profile.candidate_id = candidate_id
        candidate.resume_file_key = payload["file_key"]
        await candidates.upsert_profile(candidate, profile)
        await _audit(
            session,
            "resume.parse",
            resource_type="candidate",
            resource_id=str(candidate_id),
            region=candidate.region,
            details={"claims": len(profile.claims), "stated_years": profile.stated_years},
        )
        return {
            "candidate_id": str(candidate_id),
            "claims": len(profile.claims),
            "stated_years": profile.stated_years,
        }


@register_task("plan.generate")
async def plan_generate(payload: dict[str, Any]) -> dict[str, Any]:
    interview_id = UUID(payload["interview_id"])
    settings = get_settings()
    async with session_scope() as session:
        interviews = InterviewRepository(session)
        interview = await interviews.get(interview_id)
        if interview is None:
            raise ValueError(f"interview {interview_id} not found")
        requisition = await RequisitionRepository(session).get(interview.requisition_id)
        sheet = await TopicSheetRepository(session).get(interview.topic_sheet_id)
        if requisition is None or sheet is None:
            raise ValueError("interview is missing its requisition or topic sheet")
        candidates = CandidateRepository(session)
        candidate = await candidates.get(interview.candidate_id)
        profile_row = await candidates.get_profile(interview.candidate_id)
        resume = (
            row_to_profile(profile_row)
            if profile_row is not None
            else ResumeProfile(
                candidate_id=interview.candidate_id,
                stated_years=candidate.stated_years if candidate else None,
            )
        )
        band = ExperienceBand(interview.band)
        plan = await load_planner().generate_plan(
            interview_id=interview_id,
            requisition=row_to_requisition(requisition),
            sheet=row_to_sheet(sheet),
            resume=resume,
            llm=llm(),
            minutes_total=float(payload.get("minutes_total") or settings.interview_minutes_total),
        )
        # Band check: the resume's stated years versus the requisition band.
        stated = (
            resume.stated_years
            if resume.stated_years is not None
            else (candidate.stated_years if candidate else None)
        )
        note = band_mismatch(stated, band)
        if note and not plan.band_mismatch_note:
            plan.band_mismatch_note = note
        plan.interview_id = interview_id
        row = await interviews.save_plan(interview, plan)
        await _audit(
            session,
            "plan.generate",
            resource_type="interview",
            resource_id=str(interview_id),
            region=interview.region,
            details={
                "version": row.version,
                "items": len(plan.items),
                "band_mismatch": bool(plan.band_mismatch_note),
            },
        )
        return {
            "plan_id": str(row.id),
            "version": row.version,
            "items": len(plan.items),
            "band_mismatch_note": plan.band_mismatch_note,
        }


@register_task("copilot.curate")
async def copilot_curate(payload: dict[str, Any]) -> dict[str, Any]:
    """Curated question list for a human interviewer (``copilot`` format), from the resume."""
    interview_id = UUID(payload["interview_id"])
    async with session_scope() as session:
        interviews = InterviewRepository(session)
        interview = await interviews.get(interview_id)
        if interview is None:
            raise ValueError(f"interview {interview_id} not found")
        requisition = await RequisitionRepository(session).get(interview.requisition_id)
        sheet = await TopicSheetRepository(session).get(interview.topic_sheet_id)
        if requisition is None:
            raise ValueError("interview is missing its requisition")
        candidates = CandidateRepository(session)
        candidate = await candidates.get(interview.candidate_id)
        profile_row = await candidates.get_profile(interview.candidate_id)
        resume = (
            row_to_profile(profile_row)
            if profile_row is not None
            else ResumeProfile(
                candidate_id=interview.candidate_id,
                stated_years=candidate.stated_years if candidate else None,
            )
        )
        plan = await load_planner().generate_copilot_plan(
            interview_id=interview_id,
            requisition=row_to_requisition(requisition),
            sheet=row_to_sheet(sheet) if sheet is not None else None,
            resume=resume,
            llm=llm(),
        )
        plan.interview_id = interview_id
        row = await interviews.save_plan(interview, plan)
        await _audit(
            session,
            "copilot.curate",
            resource_type="interview",
            resource_id=str(interview_id),
            region=interview.region,
            details={"version": row.version, "topics": len(plan.items)},
        )
        return {"plan_id": str(row.id), "version": row.version, "topics": len(plan.items)}


# ---- post-interview ---------------------------------------------------------------------------


def derive_live_grades(
    interview_id: UUID, evaluations: list[TurnEvaluationRow], plan_items: list[dict[str, Any]]
) -> tuple[list[LineGrade], list[TopicGrade]]:
    """Roll the live scorer's turn evaluations up to line and topic grades (section 8)."""
    names = {str(i.get("topic_id")): str(i.get("topic_name", "")) for i in plan_items}
    ladder_titles = {
        str(ladder.get("id")): str(ladder.get("title", ""))
        for item in plan_items
        for ladder in item.get("ladders", [])
    }
    by_ladder: dict[tuple[UUID, UUID], list[TurnEvaluationRow]] = defaultdict(list)
    for ev in evaluations:
        by_ladder[(ev.topic_id, ev.ladder_id)].append(ev)
    line_grades: list[LineGrade] = []
    for (topic_id, ladder_id), evs in by_ladder.items():
        per_level: dict[int, float] = {}
        for ev in evs:
            per_level[ev.level] = max(per_level.get(ev.level, 0.0), ev.composite)
        good = [lvl for lvl, score in per_level.items() if score >= GOOD_ANSWER_THRESHOLD]
        deepest = (
            max(good)
            if good and len(evs) >= MIN_SCORED_ANSWERS_FOR_GRADE
            else (max(good) if good else None)
        )
        line_grades.append(
            LineGrade(
                interview_id=interview_id,
                topic_id=topic_id,
                ladder_id=ladder_id,
                ladder_title=ladder_titles.get(str(ladder_id), ""),
                deepest_level=deepest,
                per_level_scores=per_level,
                evidence_segment_ids=[
                    ev.segment_id for ev in evs if ev.composite >= GOOD_ANSWER_THRESHOLD
                ],
                scored_answers=len(evs),
                notes="live scorer roll-up",
                source="live",
            )
        )
    topic_grades: list[TopicGrade] = []
    lines_by_topic: dict[UUID, list[LineGrade]] = defaultdict(list)
    for lg in line_grades:
        lines_by_topic[lg.topic_id].append(lg)
    for topic_id, lines in lines_by_topic.items():
        levels = [lg.deepest_level for lg in lines if lg.deepest_level is not None]
        level = max(levels) if levels else None
        if level is not None and len(levels) >= 2 and max(levels) - min(levels) >= 2:
            level = max(1, level - 1)
        evidence = [sid for lg in lines for sid in lg.evidence_segment_ids]
        topic_grades.append(
            TopicGrade(
                interview_id=interview_id,
                topic_id=topic_id,
                topic_name=names.get(str(topic_id), ""),
                level=level,
                grade=grade_for_level(level),
                confidence=Confidence.MEDIUM
                if len(levels) >= 2 and max(levels) == min(levels)
                else Confidence.LOW,
                evidence_segment_ids=evidence,
                source="live",
            )
        )
    return line_grades, topic_grades


def topic_window(
    segments: list[TranscriptSegment],
    evaluations: Sequence[Any],
    topic_id: UUID,
) -> list[TranscriptSegment]:
    """Transcript segments that belong to one topic.

    The live engine scores every candidate answer under the topic and ladder it was asked
    for; those segments, each with the agent question that preceded it, are the evidence
    the post-interview grader may use. Grading a topic from the whole transcript would let
    answers on other topics leak into its grade.
    """
    answer_ids = {
        getattr(e, "segment_id", None)
        for e in evaluations
        if str(getattr(e, "topic_id", "")) == str(topic_id)
    }
    window: list[TranscriptSegment] = []
    for index, segment in enumerate(segments):
        if segment.id not in answer_ids:
            continue
        if index > 0:
            previous = segments[index - 1]
            if previous.speaker is Speaker.AGENT and (not window or window[-1].id != previous.id):
                window.append(previous)
        window.append(segment)
    return window


@register_task("grading.topic")
async def grading_topic(payload: dict[str, Any]) -> dict[str, Any]:
    interview_id = UUID(payload["interview_id"])
    topic_id = UUID(payload["topic_id"])
    async with session_scope() as session:
        interviews = InterviewRepository(session)
        interview = await interviews.get(interview_id)
        if interview is None:
            raise ValueError(f"interview {interview_id} not found")
        all_segments = [row_to_segment(s) for s in await interviews.list_segments(interview_id)]
        evaluations = await interviews.list_evaluations(interview_id)
        segments = topic_window(all_segments, evaluations, topic_id)
        topic_name = str(payload.get("topic_name", ""))
        if not any(seg.speaker is Speaker.CANDIDATE for seg in segments):
            # The topic was never reached (or no answer was scored under it): no grade can
            # be inferred from other topics' answers, so skip the model call entirely.
            line_grades: list[LineGrade] = []
            topic_grade = TopicGrade(
                interview_id=interview_id,
                topic_id=topic_id,
                topic_name=topic_name,
                level=None,
                grade=Grade.NOT_ENOUGH_EVIDENCE,
                confidence=Confidence.LOW,
                narrative="This topic was not reached during the interview.",
                source="post",
            )
        else:
            line_grades, topic_grade = await load_grader().grade_topic(
                interview_id=interview_id,
                topic_id=topic_id,
                topic_name=topic_name,
                band=ExperienceBand(payload.get("band") or interview.band),
                ladders=list(payload.get("ladders", [])),
                segments=segments,
                llm=llm(),
            )
        for lg in line_grades:
            lg.source = "post"
            lg.interview_id = interview_id
        topic_grade.source = "post"
        topic_grade.interview_id = interview_id
        grading = GradingRepository(session)
        await grading.replace_line_grades(interview, line_grades, source="post", topic_id=topic_id)
        await grading.replace_topic_grades(
            interview, [topic_grade], source="post", topic_id=topic_id
        )
        return {
            "topic_id": str(topic_id),
            "topic_grade": topic_grade.model_dump(mode="json"),
            "line_grades": [lg.model_dump(mode="json") for lg in line_grades],
        }


@register_task("grading.synthesise")
async def grading_synthesise(payload: dict[str, Any]) -> dict[str, Any]:
    """Join of the grading fan-out: merge live and post grades, write the report draft and
    move the interview GRADING -> IN_REVIEW."""
    interview_id = UUID(payload["interview_id"])
    aborted = bool(payload.get("aborted"))
    async with session_scope() as session:
        interviews = InterviewRepository(session)
        interview = await interviews.get(interview_id)
        if interview is None:
            raise ValueError(f"interview {interview_id} not found")
        band = ExperienceBand(interview.band)
        grading = GradingRepository(session)
        plan = await interviews.latest_plan(interview_id)
        items = list(plan.items) if plan else []
        live_lines, live_topics = derive_live_grades(
            interview_id, await interviews.list_evaluations(interview_id), items
        )
        await grading.replace_line_grades(interview, live_lines, source="live")
        await grading.replace_topic_grades(interview, live_topics, source="live")
        post_topics = [
            row_to_topic_grade(r)
            for r in await grading.list_topic_grades(interview_id, source="post")
        ]
        post_lines = [
            row_to_line_grade(r)
            for r in await grading.list_line_grades(interview_id, source="post")
        ]

        grader = load_grader()
        report: Report = await grader.synthesise_report(
            interview_id=interview_id,
            band=band,
            live_topic_grades=live_topics,
            post_topic_grades=post_topics,
            line_grades=[*live_lines, *post_lines],
            llm=llm(),
        )
        merge = getattr(grader, "merge_live_and_post", None)
        if callable(merge):
            merged = await _maybe_await(merge(live_topics, post_topics))
            if merged:
                report.topic_grades = list(merged)
        if not report.topic_grades:
            report.topic_grades = post_topics or live_topics
        report.interview_id = interview_id
        report.band = band
        report.line_grades = [*live_lines, *post_lines]
        report.model_json = {
            **report.model_json,
            "merged_topic_grades": [tg.model_dump(mode="json") for tg in report.topic_grades],
            "topics_graded": len(payload.get("results", []) or []),
        }
        latest_idv = await IdvRepository(session).latest(interview_id)
        if aborted or interview.state == InterviewState.ABORTED.value:
            report.status = ReportStatus.INCOMPLETE
        elif IdvRepository.blocks_report(latest_idv):
            report.status = ReportStatus.BLOCKED
        else:
            report.status = ReportStatus.DRAFT
        row = await grading.save_report(interview, report)
        if InterviewState(interview.state) == InterviewState.GRADING:
            await interviews.transition(interview, InterviewState.IN_REVIEW)
        await _audit(
            session,
            "report.draft",
            resource_type="report",
            resource_id=str(row.id),
            region=interview.region,
            details={
                "status": report.status.value,
                "topics": len(report.topic_grades),
                "version": row.version,
            },
        )
        return {
            "report_id": str(row.id),
            "status": report.status.value,
            "topics": len(report.topic_grades),
            "interview_state": interview.state,
        }


@register_task("integrity.summarise")
async def integrity_summarise(payload: dict[str, Any]) -> dict[str, Any]:
    interview_id = UUID(payload["interview_id"])
    async with session_scope() as session:
        interviews = InterviewRepository(session)
        interview = await interviews.get(interview_id)
        if interview is None:
            raise ValueError(f"interview {interview_id} not found")
        summary: dict[str, dict[str, Any]] = {}
        for flag in await interviews.list_flags(interview_id):
            entry = summary.setdefault(
                flag.kind, {"count": 0, "total_ms": 0, "max_confidence": 0.0}
            )
            entry["count"] += 1
            entry["total_ms"] += max(0, flag.end_ms - flag.start_ms)
            entry["max_confidence"] = max(entry["max_confidence"], flag.confidence)
        report = await GradingRepository(session).latest_report(interview_id)
        if report is not None:
            report.model_json = {**(report.model_json or {}), "integrity_summary": summary}
        return {
            "interview_id": str(interview_id),
            "summary": summary,
            "report_updated": report is not None,
        }


@register_task("idv.finalise")
async def idv_finalise(payload: dict[str, Any]) -> dict[str, Any]:
    interview_id = UUID(payload["interview_id"])
    async with session_scope() as session:
        interview = await InterviewRepository(session).get(interview_id)
        if interview is None:
            raise ValueError(f"interview {interview_id} not found")
        latest = await IdvRepository(session).latest(interview_id)
        resolved = IdvRepository.is_resolved(latest)
        blocks = IdvRepository.blocks_report(latest)
        report = await GradingRepository(session).latest_report(interview_id)
        if report is not None and report.status == ReportStatus.BLOCKED.value and not blocks:
            report.status = ReportStatus.DRAFT.value
        await _audit(
            session,
            "idv.finalise",
            resource_type="interview",
            resource_id=str(interview_id),
            region=interview.region,
            details={
                "verdict": latest.verdict if latest else None,
                "attempts": latest.attempt if latest else 0,
                "resolved": resolved,
            },
        )
        return {
            "interview_id": str(interview_id),
            "verdict": latest.verdict if latest else None,
            "resolved": resolved,
            "blocks_report": blocks,
        }


@register_task("recording.finalise")
async def recording_finalise(payload: dict[str, Any]) -> dict[str, Any]:
    interview_id = UUID(payload["interview_id"])
    async with session_scope() as session:
        interviews = InterviewRepository(session)
        interview = await interviews.get(interview_id)
        if interview is None:
            raise ValueError(f"interview {interview_id} not found")
        recording = await interviews.get_recording(interview_id)
        if recording is None:
            return {"interview_id": str(interview_id), "ok": False, "reason": "no_recording"}
        ok = bool(recording.checksum)
        await _audit(
            session,
            "recording.finalise",
            resource_type="recording",
            resource_id=str(recording.id),
            region=interview.region,
            details={"ok": ok, "bucket": recording.bucket, "egress_id": recording.egress_id},
        )
        return {
            "interview_id": str(interview_id),
            "ok": ok,
            "reason": None if ok else "missing_checksum",
            "checksum": recording.checksum,
        }


@register_task("retention.sweep")
async def retention_sweep(payload: dict[str, Any]) -> dict[str, Any]:
    """Stub: retention deletion runs per region and writes deletion events (not in v1)."""
    region = payload.get("region") or "all"
    log.info("retention sweep: nothing to delete (stub)", extra={"region": region})
    return {"region": region, "swept": 0}


# ---- Celery bridge --------------------------------------------------------------------------


def _payload_from_args(args: tuple[Any, ...]) -> dict[str, Any]:
    """Plain tasks get ``(payload,)``; chord bodies get ``(results, payload)``."""
    if len(args) == 1 and isinstance(args[0], dict):
        return dict(args[0])
    if len(args) == 2 and isinstance(args[0], list) and isinstance(args[1], dict):
        return {**args[1], "results": args[0]}
    raise TypeError(f"unexpected task arguments: {args!r}")


def _run_in_fresh_loop(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    async def _runner() -> dict[str, Any]:
        try:
            return await run_task(name, payload)
        finally:
            await dispose_engines()

    return asyncio.run(_runner())


def _register_celery_tasks() -> dict[str, Any]:
    from interview_agent.workers.celery_app import celery_app

    tasks: dict[str, Any] = {}
    for name in list(TASK_REGISTRY):

        def _make(task_name: str) -> Any:
            @celery_app.task(
                name=task_name, bind=True, acks_late=True, max_retries=3, default_retry_delay=15
            )
            def _task(self: Any, *args: Any) -> dict[str, Any]:
                payload = _payload_from_args(args)
                try:
                    return _run_in_fresh_loop(task_name, payload)
                except Exception as exc:
                    log.warning("task %s failed (%s); retrying", task_name, type(exc).__name__)
                    raise self.retry(exc=exc) from exc

            return _task

        tasks[name] = _make(name)
    return tasks


CELERY_TASKS = _register_celery_tasks()
