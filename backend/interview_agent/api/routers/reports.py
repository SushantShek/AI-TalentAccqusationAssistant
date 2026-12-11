"""Console API: reports with evidence, overrides and publishing."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from interview_agent.api.deps import Ctx, CtxDep, interview_resource, load_interview_and_requisition
from interview_agent.api.errors import ConflictError, NotFoundError
from interview_agent.api.schemas import (
    OverrideIn,
    PublishOut,
    QAInterviewAnswerOut,
    QAInterviewOut,
    ReportOut,
    TopicGradeOut,
)
from interview_agent.core.models import GradeOverride, InterviewState, Report, ReportStatus, utcnow
from interview_agent.db.models import InterviewRow, QAInterviewRow, ReportRow, RequisitionRow
from interview_agent.db.repositories.grading import GradingRepository
from interview_agent.db.repositories.idv import IdvRepository, row_to_idv
from interview_agent.db.repositories.interviews import (
    InterviewRepository,
    row_to_flag,
    row_to_segment,
)

router = APIRouter(tags=["reports"])

MIN_REASON_LENGTH = 10


def report_action(row: ReportRow) -> str:
    return "read_published" if row.status == ReportStatus.PUBLISHED.value else "read_draft"


async def publish_blockers(
    ctx: Ctx, interview: InterviewRow, report: ReportRow, domain: Report
) -> list[str]:
    blockers: list[str] = []
    latest_idv = await IdvRepository(ctx.session, ctx.scope).latest(interview.id)
    if not IdvRepository.is_resolved(latest_idv):
        blockers.append("idv_not_confirmed")
    if any(len((o.reason or "").strip()) < MIN_REASON_LENGTH for o in domain.overrides):
        blockers.append("override_without_reason")
    if report.status not in {ReportStatus.DRAFT.value, ReportStatus.IN_REVIEW.value}:
        blockers.append(f"report_status_{report.status}")
    if InterviewState(interview.state) != InterviewState.IN_REVIEW:
        blockers.append(f"interview_state_{interview.state}")
    return blockers


async def report_out(ctx: Ctx, interview: InterviewRow, row: ReportRow) -> ReportOut:
    grading = GradingRepository(ctx.session, ctx.scope)
    domain = await grading.load_report(row)
    interviews = InterviewRepository(ctx.session, ctx.scope)
    segments = {s.id: row_to_segment(s) for s in await interviews.list_segments(interview.id)}
    effective = GradingRepository.effective_grades(domain)
    topic_grades = [
        TopicGradeOut(
            **tg.model_dump(),
            effective_grade=effective.get(tg.topic_id, tg.grade),
            evidence=[segments[sid] for sid in tg.evidence_segment_ids if sid in segments],
        )
        for tg in domain.topic_grades
    ]
    flags = [row_to_flag(f) for f in await interviews.list_flags(interview.id)]
    latest_idv = await IdvRepository(ctx.session, ctx.scope).latest(interview.id)
    domain.integrity_flags = flags
    domain.idv = row_to_idv(latest_idv) if latest_idv else None
    blockers = await publish_blockers(ctx, interview, row, domain)
    qa_row = await ctx.session.scalar(
        select(QAInterviewRow)
        .options(selectinload(QAInterviewRow.answers))
        .where(QAInterviewRow.interview_id == interview.id)
    )
    qa_result = None
    if qa_row is not None:
        qa_result = QAInterviewOut(
            started_at=qa_row.started_at,
            ended_at=qa_row.ended_at,
            end_reason=qa_row.end_reason,
            score_out_of_10=qa_row.score_out_of_10,
            answers=[
                QAInterviewAnswerOut(
                    position=answer.position,
                    question_id=answer.question_id,
                    question_text=answer.question_text,
                    kind=answer.kind,
                    answer_text=answer.answer_text,
                    definition_score=answer.definition_score,
                    why_score=answer.why_score,
                    score=answer.score,
                    red_flag=answer.red_flag,
                    notes=answer.notes,
                )
                for answer in qa_row.answers
            ],
        )
    return ReportOut.from_report(
        domain,
        topic_grades=topic_grades,
        publish_blockers=blockers,
        qa_result=qa_result,
    )


async def load_report(
    ctx: Ctx, report_id: UUID, *, for_update: bool = False
) -> tuple[ReportRow, InterviewRow, RequisitionRow]:
    row = await GradingRepository(ctx.session, ctx.scope).get_report(
        report_id, for_update=for_update
    )
    if row is None:
        raise NotFoundError("report")
    interview, requisition = await load_interview_and_requisition(
        ctx, row.interview_id, for_update=for_update
    )
    return row, interview, requisition


@router.get("/reports/{report_id}", response_model=ReportOut)
async def get_report(report_id: UUID, ctx: CtxDep) -> ReportOut:
    row, interview, requisition = await load_report(ctx, report_id)
    resource = interview_resource(
        "report", interview, requisition, resource_id=str(row.id), status=row.status
    )
    await ctx.authorize(resource, report_action(row))
    await ctx.record(
        "report.view", resource, details={"version": row.version, "status": row.status}
    )
    return await report_out(ctx, interview, row)


@router.get("/interviews/{interview_id}/report", response_model=ReportOut)
async def get_interview_report(interview_id: UUID, ctx: CtxDep) -> ReportOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    row = await GradingRepository(ctx.session, ctx.scope).latest_report(interview_id)
    if row is None:
        raise NotFoundError("report")
    resource = interview_resource(
        "report", interview, requisition, resource_id=str(row.id), status=row.status
    )
    await ctx.authorize(resource, report_action(row))
    await ctx.record(
        "report.view", resource, details={"version": row.version, "status": row.status}
    )
    return await report_out(ctx, interview, row)


@router.post("/reports/{report_id}/overrides", response_model=ReportOut, status_code=201)
async def add_override(report_id: UUID, body: OverrideIn, ctx: CtxDep) -> ReportOut:
    row, interview, requisition = await load_report(ctx, report_id, for_update=True)
    resource = interview_resource(
        "report", interview, requisition, resource_id=str(row.id), status=row.status
    )
    await ctx.authorize(resource, "override")
    if row.status == ReportStatus.PUBLISHED.value:
        raise ConflictError("published reports cannot be overridden")
    grading = GradingRepository(ctx.session, ctx.scope)
    domain = await grading.load_report(row)
    effective = GradingRepository.effective_grades(domain)
    if body.topic_id not in effective:
        raise NotFoundError("topic grade")
    override = GradeOverride(
        report_id=row.id,
        topic_id=body.topic_id,
        from_grade=effective[body.topic_id],
        to_grade=body.to_grade,
        reason_category=body.reason_category,
        reason=body.reason.strip(),
        reviewer_id=ctx.actor_uuid,
    )
    await grading.add_override(row, override)
    await ctx.record(
        "report.override",
        resource,
        details={
            "topic_id": str(body.topic_id),
            "from_grade": override.from_grade.value,
            "to_grade": override.to_grade.value,
            "reason_category": body.reason_category,
            "reason": override.reason,
        },
    )
    return await report_out(ctx, interview, row)


@router.post("/reports/{report_id}/publish", response_model=PublishOut)
async def publish_report(report_id: UUID, ctx: CtxDep) -> PublishOut:
    row, interview, requisition = await load_report(ctx, report_id, for_update=True)
    resource = interview_resource(
        "report", interview, requisition, resource_id=str(row.id), status=row.status
    )
    await ctx.authorize(resource, "publish")
    grading = GradingRepository(ctx.session, ctx.scope)
    domain = await grading.load_report(row)
    blockers = await publish_blockers(ctx, interview, row, domain)
    if blockers:
        await ctx.record("report.publish.blocked", resource, details={"blockers": blockers})
        raise ConflictError("report cannot be published", blockers=blockers)
    await InterviewRepository(ctx.session, ctx.scope).transition(
        interview, InterviewState.PUBLISHED
    )
    row.status = ReportStatus.PUBLISHED.value
    row.published_by = ctx.actor_uuid
    row.published_at = utcnow()
    await ctx.session.flush()
    await ctx.record(
        "report.publish",
        resource,
        details={"version": row.version, "overrides": len(domain.overrides)},
    )
    return PublishOut(
        report_id=row.id, status=ReportStatus.PUBLISHED, published_at=row.published_at
    )
