"""Agent / worker API (``/agent/v1``), authenticated with the service token."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from interview_agent.api.deps import (
    ServiceCtx,
    ServiceCtxDep,
    await_run,
    load_interview_and_requisition,
)
from interview_agent.api.errors import ConflictError
from interview_agent.api.live import build_live_status
from interview_agent.api.postflow import start_post_interview
from interview_agent.api.schemas import (
    AgentBatchIn,
    AgentContextOut,
    AgentIdvIn,
    AgentModeOut,
    AgentQAContextOut,
    AgentQAResultIn,
    AgentRecordingIn,
    AgentStateIn,
    LiveStatus,
)
from interview_agent.config import get_settings
from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import (
    IdvCheck,
    InterviewState,
    Recording,
    Region,
    TurnEvaluation,
)
from interview_agent.core.modes import effective_interview_mode
from interview_agent.db.models import InterviewRow, QAInterviewAnswerRow, QAInterviewRow
from interview_agent.db.repositories.candidates import CandidateRepository
from interview_agent.db.repositories.idv import IdvRepository, row_to_idv
from interview_agent.db.repositories.interviews import (
    InterviewRepository,
    row_to_flag,
    row_to_interview,
    row_to_plan,
    row_to_recording,
)

router = APIRouter(prefix="/interviews", tags=["agent"])
NL = chr(10)


async def _live_status(
    ctx: ServiceCtx, interview: InterviewRow, *, last_agent_text: str | None = None
) -> LiveStatus:
    repo = InterviewRepository(ctx.session)
    plan = await repo.latest_plan(interview.id)
    flags = [row_to_flag(f) for f in await repo.list_flags(interview.id)]
    status = build_live_status(
        interview,
        plan_items=list(plan.items) if plan else None,
        flags=flags[-20:],
        last_agent_text=last_agent_text,
    )
    await ctx.live.publish(status)
    return status


@router.get("/{interview_id}/mode", response_model=AgentModeOut)
async def get_mode(interview_id: UUID, ctx: ServiceCtxDep) -> AgentModeOut:
    """Which interviewer runs this room. Cheap: the agent calls it before choosing a flow,
    so the question-bank path never pays for plan generation and vice versa."""
    interview, _ = await load_interview_and_requisition(ctx, interview_id)
    mode = effective_interview_mode(interview.interview_mode, get_settings().interview_mode)
    return AgentModeOut(
        interview_id=interview.id,
        interview_mode=mode,
        source="interview" if interview.interview_mode else "default",
    )


@router.get("/{interview_id}/qa-context", response_model=AgentQAContextOut)
async def get_qa_context(interview_id: UUID, ctx: ServiceCtxDep) -> AgentQAContextOut:
    """Light context for the question-bank interview: name and resume text, no plan generation."""
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    candidates = CandidateRepository(ctx.session)
    candidate = await candidates.get(interview.candidate_id)
    profile = await candidates.get_profile(interview.candidate_id)
    idv_attempts = len(await IdvRepository(ctx.session).list_all(interview_id))
    name = candidate.full_name.strip() if candidate else ""
    parts: list[str] = []
    if profile is not None:
        parts.append(profile.summary or "")
        for claim in profile.claims or []:
            if isinstance(claim, dict):
                parts.append(str(claim.get("text", "")))
                parts.extend(str(t) for t in claim.get("technologies", []) or [])
    await ctx.record(
        "agent.qa_context",
        resource_type="interview",
        resource_id=str(interview_id),
        region=interview.region,
    )
    return AgentQAContextOut(
        candidate_name=name or "Candidate",
        candidate_first_name=(name.split() or ["there"])[0],
        resume_text=NL.join(p for p in parts if p),
        language=interview.language,
        region=Region(interview.region),
        interview_state=interview.state,
        closing_script=requisition.closing_script or "",
        idv_attempts=idv_attempts,
        interview_mode=effective_interview_mode(
            interview.interview_mode, get_settings().interview_mode
        ),
    )


@router.post("/{interview_id}/qa-result", status_code=204)
async def post_qa_result(interview_id: UUID, body: AgentQAResultIn, ctx: ServiceCtxDep) -> None:
    """Persist the question-bank grader's result against the scheduled interview."""
    interview, _ = await load_interview_and_requisition(ctx, interview_id)
    candidate = await CandidateRepository(ctx.session).get(interview.candidate_id)
    result = await ctx.session.scalar(
        select(QAInterviewRow).where(QAInterviewRow.interview_id == interview.id)
    )
    values = {
        "region": interview.region,
        "candidate_name": candidate.full_name if candidate else body.candidate_name,
        "started_at": body.started_at,
        "ended_at": body.ended_at,
        "end_reason": body.end_reason,
        "score_out_of_10": body.score_out_of_10,
        "report_path": body.report_path,
    }
    if result is None:
        result = QAInterviewRow(interview_id=interview.id, **values)
        ctx.session.add(result)
    else:
        for key, value in values.items():
            setattr(result, key, value)
        result.answers.clear()
    result.answers.extend(
        QAInterviewAnswerRow(
            region=interview.region,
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
        for answer in body.answers
    )
    await ctx.session.flush()
    await ctx.record(
        "interview.qa_result",
        resource_type="interview",
        resource_id=str(interview.id),
        region=interview.region,
        details={"score_out_of_10": body.score_out_of_10, "answers": len(body.answers)},
    )


@router.get("/{interview_id}/context", response_model=AgentContextOut)
async def get_context(interview_id: UUID, ctx: ServiceCtxDep) -> AgentContextOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    repo = InterviewRepository(ctx.session)
    plan = await repo.latest_plan(interview_id)
    if plan is None:
        # The recruiter did not preview a plan; generate one now.
        await ctx.session.commit()
        run_id = await ctx.runner.submit(
            "plan.generate",
            {"interview_id": str(interview_id)},
            idempotency_key=f"plan.generate:{interview_id}:agent",
        )
        status = await await_run(ctx.runner, run_id, timeout_seconds=60.0)
        if status.state != "succeeded":
            raise HTTPException(
                status_code=503,
                detail=f"plan not ready: {status.state} {status.error or ''}".strip(),
            )
        plan = await repo.latest_plan(interview_id)
        if plan is None:
            raise HTTPException(status_code=500, detail="plan was not stored")
    candidates = CandidateRepository(ctx.session)
    candidate = await candidates.get(interview.candidate_id)
    profile = await candidates.get_profile(interview.candidate_id)
    idv_attempts = len(await IdvRepository(ctx.session).list_all(interview_id))
    await ctx.record(
        "agent.context",
        resource_type="interview",
        resource_id=str(interview_id),
        region=interview.region,
    )
    return AgentContextOut(
        interview=row_to_interview(interview),
        plan=row_to_plan(plan),
        band=ExperienceBand(interview.band),
        candidate_first_name=(candidate.full_name.split() or ["there"])[0]
        if candidate
        else "there",
        resume_summary=profile.summary if profile else "",
        closing_script=requisition.closing_script,
        language=interview.language,
        region=Region(interview.region),
        idv_attempts=idv_attempts,
        interview_mode=effective_interview_mode(
            interview.interview_mode, get_settings().interview_mode
        ),
    )


@router.post("/{interview_id}/events", response_model=LiveStatus)
async def post_events(interview_id: UUID, body: AgentBatchIn, ctx: ServiceCtxDep) -> LiveStatus:
    interview, _ = await load_interview_and_requisition(ctx, interview_id)
    repo = InterviewRepository(ctx.session)
    for segment in body.segments:
        segment.interview_id = interview.id
    evaluations: list[TurnEvaluation] = []
    for raw in body.evaluations:
        data = {**raw, "interview_id": str(interview.id)}
        try:
            evaluations.append(TurnEvaluation.model_validate(data))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"invalid evaluation: {exc}") from exc
    for flag in body.flags:
        flag.interview_id = interview.id
    added_segments = await repo.add_segments(interview, body.segments)
    added_evaluations = await repo.add_evaluations(interview, evaluations)
    added_flags = await repo.add_flags(interview, body.flags)
    if body.checkpoint is not None:
        interview.last_checkpoint = body.checkpoint
    if body.last_agent_text is not None:
        interview.last_agent_text = body.last_agent_text
    ended = False
    if body.state is not None:
        before = InterviewState(interview.state)
        await repo.transition(interview, body.state)
        ended = before != body.state and body.state == InterviewState.ENDED
    await ctx.session.flush()
    await ctx.record(
        "agent.events",
        resource_type="interview",
        resource_id=str(interview.id),
        region=interview.region,
        details={
            "segments": added_segments,
            "evaluations": added_evaluations,
            "flags": added_flags,
            "state": interview.state,
        },
    )
    if ended:
        await ctx.session.commit()
        await start_post_interview(ctx.session, ctx.runner, interview)
        interview = (await load_interview_and_requisition(ctx, interview_id))[0]
    return await _live_status(ctx, interview, last_agent_text=body.last_agent_text)


@router.post("/{interview_id}/state", response_model=LiveStatus)
async def post_state(interview_id: UUID, body: AgentStateIn, ctx: ServiceCtxDep) -> LiveStatus:
    interview, _ = await load_interview_and_requisition(ctx, interview_id)
    repo = InterviewRepository(ctx.session)
    before = InterviewState(interview.state)
    if body.state in {InterviewState.GRADING, InterviewState.IN_REVIEW, InterviewState.PUBLISHED}:
        raise ConflictError("post-interview states are driven by the workers and reviewers")
    await repo.transition(interview, body.state)
    await ctx.record(
        "agent.state",
        resource_type="interview",
        resource_id=str(interview.id),
        region=interview.region,
        details={"from": before.value, "to": body.state.value},
    )
    if body.state == InterviewState.ENDED and before != InterviewState.ENDED:
        await ctx.session.commit()
        await start_post_interview(ctx.session, ctx.runner, interview)
        interview = (await load_interview_and_requisition(ctx, interview_id))[0]
    return await _live_status(ctx, interview)


@router.post("/{interview_id}/idv", response_model=IdvCheck, status_code=201)
async def post_idv(interview_id: UUID, body: AgentIdvIn, ctx: ServiceCtxDep) -> IdvCheck:
    interview, _ = await load_interview_and_requisition(ctx, interview_id)
    check = IdvCheck(interview_id=interview.id, **body.model_dump())
    row = await IdvRepository(ctx.session).add(interview, check)
    await ctx.record(
        "idv.verdict",
        resource_type="idv_check",
        resource_id=str(row.id),
        region=interview.region,
        details={
            "attempt": body.attempt,
            "provider": body.provider,
            "verdict": body.verdict.value,
            "reason_codes": body.reason_codes,
            "payload_hash": body.payload_hash,
            "id_frame_key": body.id_frame_key,
            "selfie_frame_key": body.selfie_frame_key,
        },
    )
    return row_to_idv(row)


@router.post("/{interview_id}/recording", response_model=Recording, status_code=201)
async def post_recording(
    interview_id: UUID, body: AgentRecordingIn, ctx: ServiceCtxDep
) -> Recording:
    interview, _ = await load_interview_and_requisition(ctx, interview_id)
    recording = Recording(interview_id=interview.id, **body.model_dump())
    row = await InterviewRepository(ctx.session).upsert_recording(interview, recording)
    await ctx.record(
        "recording.register",
        resource_type="recording",
        resource_id=str(row.id),
        region=interview.region,
        details={
            "bucket": body.bucket,
            "egress_id": body.egress_id,
            "checksum_present": bool(body.checksum),
        },
    )
    if body.checksum:
        await ctx.session.commit()
        await ctx.runner.submit(
            "recording.finalise",
            {"interview_id": str(interview.id)},
            idempotency_key=f"recording.finalise:{interview.id}:{body.checksum[:16]}",
        )
    return row_to_recording(row)
