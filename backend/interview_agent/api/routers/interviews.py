"""Console API: interviews, join links, plans, live view, transcript, recording, abort."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse

from interview_agent.api.authz import ResourceRef
from interview_agent.api.deps import (
    Ctx,
    CtxDep,
    await_run,
    interview_resource,
    load_interview_and_requisition,
    requisition_resource,
)
from interview_agent.api.errors import ConflictError, NotFoundError
from interview_agent.api.live import build_live_status, sse_event
from interview_agent.api.postflow import start_post_interview
from interview_agent.api.schemas import (
    InterviewCreate,
    InterviewOut,
    JoinLinkOut,
    LiveStatus,
    PlanOut,
    PlanPatch,
    PresignedUrlOut,
    RunStatusOut,
    TranscriptOut,
)
from interview_agent.config import get_settings
from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import Interview, InterviewState, Region
from interview_agent.core.modes import effective_interview_mode
from interview_agent.core.state import LIVE_STATES
from interview_agent.db.models import InterviewRow, RequisitionRow
from interview_agent.db.repositories.candidates import CandidateRepository
from interview_agent.db.repositories.grading import GradingRepository
from interview_agent.db.repositories.interviews import (
    InterviewRepository,
    row_to_flag,
    row_to_interview,
    row_to_plan,
    row_to_segment,
)
from interview_agent.db.repositories.requisitions import RequisitionRepository
from interview_agent.db.repositories.topic_sheets import TopicSheetRepository

router = APIRouter(prefix="/interviews", tags=["interviews"])

TERMINAL_FOR_LIVE = {
    InterviewState.ENDED,
    InterviewState.GRADING,
    InterviewState.IN_REVIEW,
    InterviewState.PUBLISHED,
    InterviewState.ABORTED,
}


def room_name_for(interview_id: UUID) -> str:
    return f"interview-{interview_id}"


async def interview_out(
    ctx: Ctx, interview: InterviewRow, requisition: RequisitionRow, *, join_url: str | None = None
) -> InterviewOut:
    candidate = await CandidateRepository(ctx.session, ctx.scope).get(interview.candidate_id)
    report = await GradingRepository(ctx.session, ctx.scope).latest_report(interview.id)
    return InterviewOut(
        **row_to_interview(interview).model_dump(),
        candidate_name=candidate.full_name if candidate else None,
        requisition_title=requisition.title,
        join_url=join_url,
        report_id=report.id if report else None,
    )


async def issue_join_link(ctx: Ctx, interview: InterviewRow) -> tuple[str, Any]:
    from interview_agent.api.auth import issue_candidate_token

    issued = issue_candidate_token(interview.id, ctx.settings)
    await InterviewRepository(ctx.session, ctx.scope).add_join_token(
        interview, issued.token_hash, issued.expires_at
    )
    return f"{ctx.settings.candidate_app_url.rstrip('/')}/join/{issued.token}", issued.expires_at


@router.post("", response_model=InterviewOut, status_code=201)
async def create_interview(body: InterviewCreate, ctx: CtxDep) -> InterviewOut:
    requisition = await RequisitionRepository(ctx.session, ctx.scope).get(body.requisition_id)
    if requisition is None:
        raise NotFoundError("requisition")
    await ctx.authorize(
        ResourceRef(
            kind="interview",
            id="new",
            region=requisition.region,
            business_unit=requisition.business_unit,
            requisition_id=str(requisition.id),
            owner_id=str(requisition.owner_id or ""),
        ),
        "create",
    )
    candidate = await CandidateRepository(ctx.session, ctx.scope).get(body.candidate_id)
    if candidate is None:
        raise NotFoundError("candidate")
    if candidate.region != requisition.region:
        raise ConflictError("candidate and requisition must be in the same region")
    if requisition.status != "open":
        raise ConflictError("requisition is closed")
    sheet = await TopicSheetRepository(ctx.session, ctx.scope).active_for_requisition(
        requisition.id
    )
    if sheet is None:
        raise ConflictError("requisition has no topic sheet yet")
    interview = Interview(
        requisition_id=requisition.id,
        candidate_id=candidate.id,
        topic_sheet_id=sheet.id,
        region=Region(requisition.region),
        band=ExperienceBand(requisition.band),
        scheduled_at=body.scheduled_at,
        language=body.language,
        # Fixed at scheduling time: a later change of INTERVIEW_MODE does not alter it.
        interview_mode=effective_interview_mode(body.interview_mode, get_settings().interview_mode),
    )
    interview.room_name = room_name_for(interview.id)
    row = await InterviewRepository(ctx.session, ctx.scope).create(interview)
    join_url, _ = await issue_join_link(ctx, row)
    await ctx.record(
        "interview.create",
        interview_resource("interview", row, requisition),
        details={
            "scheduled_at": body.scheduled_at.isoformat(),
            "topic_sheet_version": sheet.version,
            "interview_mode": interview.interview_mode,
        },
    )
    if interview.interview_mode == "copilot":
        # Curate the interviewer's question list now so the copilot tab is ready when the
        # interview starts (start also generates it on demand). The task runs in its own
        # session, so commit first; the in-process runner executes it right here.
        await ctx.session.commit()
        await ctx.runner.submit(
            "copilot.curate",
            {"interview_id": str(row.id)},
            idempotency_key=f"copilot.curate:{row.id}",
        )
        await ctx.rescope()
        await ctx.session.refresh(row)
        await ctx.session.refresh(requisition)
    return await interview_out(ctx, row, requisition, join_url=join_url)


@router.get("", response_model=list[InterviewOut])
async def list_interviews(
    ctx: CtxDep,
    requisition_id: Annotated[UUID | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[InterviewOut]:
    repo = InterviewRepository(ctx.session, ctx.scope)
    rows = await repo.list_all(requisition_id=requisition_id, state=state, limit=limit)
    reqs = RequisitionRepository(ctx.session, ctx.scope)
    pairs: list[tuple[ResourceRef, tuple[InterviewRow, RequisitionRow]]] = []
    for row in rows:
        requisition = await reqs.get(row.requisition_id)
        if requisition is not None:
            pairs.append((interview_resource("interview", row, requisition), (row, requisition)))
    allowed = await ctx.filter_allowed(pairs, "read")
    return [await interview_out(ctx, i, r) for i, r in allowed]


@router.get("/{interview_id}", response_model=InterviewOut)
async def get_interview(interview_id: UUID, ctx: CtxDep) -> InterviewOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), "read")
    return await interview_out(ctx, interview, requisition)


@router.post("/{interview_id}/join-link", response_model=JoinLinkOut)
async def reissue_join_link(interview_id: UUID, ctx: CtxDep) -> JoinLinkOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), "create")
    if InterviewState(interview.state) != InterviewState.SCHEDULED:
        raise ConflictError("join links can only be reissued before the candidate joins")
    repo = InterviewRepository(ctx.session, ctx.scope)
    await repo.revoke_join_tokens(interview.id)
    join_url, expires_at = await issue_join_link(ctx, interview)
    await ctx.record(
        "interview.join_link.reissue", interview_resource("interview", interview, requisition)
    )
    return JoinLinkOut(interview_id=interview.id, join_url=join_url, expires_at=expires_at)


# ---- plan -------------------------------------------------------------------------------


@router.post(
    "/{interview_id}/plan", response_model=PlanOut, responses={202: {"model": RunStatusOut}}
)
async def generate_plan(interview_id: UUID, ctx: CtxDep) -> PlanOut | JSONResponse:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), "edit_plan")
    await ctx.commit()
    run_id = await ctx.runner.submit(
        "plan.generate",
        {"interview_id": str(interview_id)},
        idempotency_key=f"plan.generate:{interview_id}:{ctx.request.state.request_id}",
    )
    status = await await_run(ctx.runner, run_id)
    if status.state == "failed":
        raise HTTPException(status_code=422, detail=f"plan generation failed: {status.error}")
    if status.state != "succeeded":
        return JSONResponse(
            status_code=202,
            content=RunStatusOut(run_id=run_id, state=status.state).model_dump(mode="json"),
        )
    plan = await InterviewRepository(ctx.session, ctx.scope).latest_plan(interview_id)
    if plan is None:
        raise HTTPException(status_code=500, detail="plan was not stored")
    await ctx.record(
        "plan.generate",
        interview_resource("interview", interview, requisition),
        details={"version": plan.version},
    )
    return PlanOut(**row_to_plan(plan).model_dump())


@router.get("/{interview_id}/plan", response_model=PlanOut)
async def get_plan(interview_id: UUID, ctx: CtxDep) -> PlanOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), "read_plan")
    plan = await InterviewRepository(ctx.session, ctx.scope).latest_plan(interview_id)
    if plan is None:
        raise NotFoundError("plan")
    return PlanOut(**row_to_plan(plan).model_dump())


@router.patch("/{interview_id}/plan", response_model=PlanOut)
async def patch_plan(interview_id: UUID, body: PlanPatch, ctx: CtxDep) -> PlanOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), "edit_plan")
    if InterviewState(interview.state) != InterviewState.SCHEDULED:
        raise ConflictError("the plan can only be edited before the interview starts")
    repo = InterviewRepository(ctx.session, ctx.scope)
    current = await repo.latest_plan(interview_id)
    if current is None:
        raise NotFoundError("plan")
    plan = row_to_plan(current)
    pins, excludes, includes = (
        set(body.pin_topic_ids),
        set(body.exclude_topic_ids),
        set(body.include_topic_ids),
    )
    known = {item.topic_id for item in plan.items}
    unknown = (pins | excludes | includes) - known
    if unknown:
        raise HTTPException(
            status_code=422, detail=f"unknown topic ids: {sorted(str(u) for u in unknown)}"
        )
    for item in plan.items:
        if item.topic_id in pins:
            item.pinned, item.excluded = True, False
        if item.topic_id in includes:
            item.excluded = False
        if item.topic_id in excludes:
            item.excluded, item.pinned = True, False
    plan.generated_by = "recruiter"
    plan.id = UUID(int=0)  # replaced by a fresh id below
    from uuid import uuid4

    plan.id = uuid4()
    saved = await repo.save_plan(interview, plan)
    await ctx.record(
        "plan.patch",
        interview_resource("interview", interview, requisition),
        details={
            "version": saved.version,
            "pinned": len(pins),
            "excluded": len(excludes),
            "included": len(includes),
        },
    )
    return PlanOut(**row_to_plan(saved).model_dump())


# ---- live, transcript, recording ----------------------------------------------------------


async def live_snapshot(ctx: Ctx, interview: InterviewRow) -> LiveStatus:
    repo = InterviewRepository(ctx.session, ctx.scope)
    cached = await ctx.live.last(interview.id)
    if cached is not None and cached.state == InterviewState(interview.state):
        return cached
    plan = await repo.latest_plan(interview.id)
    flags = [row_to_flag(f) for f in await repo.list_flags(interview.id)]
    return build_live_status(
        interview, plan_items=list(plan.items) if plan else None, flags=flags[-20:]
    )


@router.get("/{interview_id}/live", response_model=LiveStatus)
async def live_view(
    interview_id: UUID,
    ctx: CtxDep,
    snapshot: Annotated[bool, Query(description="Return one JSON snapshot instead of SSE")] = False,
    once: Annotated[bool, Query(description="SSE: send the snapshot and close")] = False,
) -> LiveStatus | StreamingResponse:
    """Server-sent events (``event: status``) from Redis ``interview:{id}:live``; the first
    event is a snapshot (Redis last-known or DB fallback)."""
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), "read_live")
    status = await live_snapshot(ctx, interview)
    if snapshot:
        return status
    # Release the request transaction before streaming so no connection is held open.
    await ctx.session.commit()
    live = ctx.live
    finished = status.state in TERMINAL_FOR_LIVE

    async def stream() -> AsyncIterator[str]:
        yield sse_event("status", status.model_dump_json())
        if once or finished:
            return
        async for update in live.subscribe(interview_id):
            yield sse_event("status", update.model_dump_json())
            if update.state in TERMINAL_FOR_LIVE:
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{interview_id}/transcript", response_model=TranscriptOut)
async def get_transcript(interview_id: UUID, ctx: CtxDep) -> TranscriptOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("transcript", interview, requisition), "read")
    rows = await InterviewRepository(ctx.session, ctx.scope).list_segments(interview_id)
    await ctx.record(
        "transcript.view",
        interview_resource("transcript", interview, requisition),
        details={"segments": len(rows)},
    )
    return TranscriptOut(interview_id=interview_id, segments=[row_to_segment(r) for r in rows])


@router.get("/{interview_id}/recording-url", response_model=PresignedUrlOut)
async def get_recording_url(interview_id: UUID, ctx: CtxDep) -> PresignedUrlOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("recording", interview, requisition), "read")
    recording = await InterviewRepository(ctx.session, ctx.scope).get_recording(interview_id)
    if recording is None:
        raise NotFoundError("recording")
    expires = ctx.settings.presign_expiry_seconds
    url = await ctx.store.presign_get(
        recording.bucket, recording.object_key, expires_seconds=expires
    )
    await ctx.record(
        "recording.view",
        interview_resource("recording", interview, requisition, resource_id=str(recording.id)),
        details={"bucket": recording.bucket, "expires_in_seconds": expires},
    )
    return PresignedUrlOut(url=url, expires_in_seconds=expires)


@router.post("/{interview_id}/abort", response_model=InterviewOut)
async def abort_interview(interview_id: UUID, ctx: CtxDep) -> InterviewOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("interview", interview, requisition), "abort")
    repo = InterviewRepository(ctx.session, ctx.scope)
    was_live = InterviewState(interview.state) in LIVE_STATES
    await repo.transition(interview, InterviewState.ABORTED)
    await repo.revoke_join_tokens(interview.id)
    await ctx.record(
        "interview.abort",
        interview_resource("interview", interview, requisition),
        details={"was_live": was_live},
    )
    await start_post_interview(ctx.session, ctx.runner, interview)
    await ctx.rescope()
    interview = (await load_interview_and_requisition(ctx, interview_id))[0]
    return await interview_out(ctx, interview, requisition)


__all__ = ["requisition_resource", "router"]
