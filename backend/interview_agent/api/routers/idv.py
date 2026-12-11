"""Console API: identity verification verdicts, frames and the human decision."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from interview_agent.api.deps import Ctx, CtxDep, interview_resource, load_interview_and_requisition
from interview_agent.api.errors import NotFoundError
from interview_agent.api.schemas import IdvCheckOut, IdvDecisionIn
from interview_agent.core.models import ReportStatus
from interview_agent.db.models import IdvCheckRow
from interview_agent.db.repositories.grading import GradingRepository
from interview_agent.db.repositories.idv import IdvRepository, row_to_idv

router = APIRouter(prefix="/interviews", tags=["idv"])


async def idv_out(ctx: Ctx, row: IdvCheckRow, *, with_frames: bool) -> IdvCheckOut:
    out = IdvCheckOut(**row_to_idv(row).model_dump())
    if with_frames:
        bucket = ctx.settings.idv_vault_bucket(row.region)
        expires = ctx.settings.presign_expiry_seconds
        if row.id_frame_key:
            out.id_frame_url = await ctx.store.presign_get(
                bucket, row.id_frame_key, expires_seconds=expires
            )
        if row.selfie_frame_key:
            out.selfie_frame_url = await ctx.store.presign_get(
                bucket, row.selfie_frame_key, expires_seconds=expires
            )
    return out


@router.get("/{interview_id}/idv", response_model=IdvCheckOut)
async def get_idv(interview_id: UUID, ctx: CtxDep) -> IdvCheckOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("idv_check", interview, requisition), "read")
    row = await IdvRepository(ctx.session, ctx.scope).latest(interview_id)
    if row is None:
        raise NotFoundError("idv check")
    await ctx.record(
        "idv.view",
        interview_resource("idv_check", interview, requisition, resource_id=str(row.id)),
        details={"attempt": row.attempt, "verdict": row.verdict, "frames": bool(row.id_frame_key)},
    )
    return await idv_out(ctx, row, with_frames=True)


@router.get("/{interview_id}/idv/history", response_model=list[IdvCheckOut])
async def idv_history(interview_id: UUID, ctx: CtxDep) -> list[IdvCheckOut]:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("idv_check", interview, requisition), "read")
    rows = await IdvRepository(ctx.session, ctx.scope).list_all(interview_id)
    return [await idv_out(ctx, r, with_frames=False) for r in rows]


@router.post("/{interview_id}/idv/decision", response_model=IdvCheckOut)
async def decide_idv(interview_id: UUID, body: IdvDecisionIn, ctx: CtxDep) -> IdvCheckOut:
    interview, requisition = await load_interview_and_requisition(ctx, interview_id)
    await ctx.authorize(interview_resource("idv_check", interview, requisition), "decide")
    idv = IdvRepository(ctx.session, ctx.scope)
    row = await idv.latest(interview_id, for_update=True)
    if row is None:
        raise NotFoundError("idv check")
    row.reviewer_decision = body.decision
    row.reviewer_id = ctx.actor_uuid
    row.reviewer_note = body.note
    await ctx.session.flush()
    # A blocked draft becomes reviewable once a human confirms the identity.
    grading = GradingRepository(ctx.session, ctx.scope)
    report = await grading.latest_report(interview_id)
    if (
        report is not None
        and report.status == ReportStatus.BLOCKED.value
        and body.decision == "confirmed"
    ):
        report.status = ReportStatus.DRAFT.value
        await ctx.session.flush()
    await ctx.record(
        "idv.decision",
        interview_resource("idv_check", interview, requisition, resource_id=str(row.id)),
        details={
            "decision": body.decision,
            "attempt": row.attempt,
            "provider_verdict": row.verdict,
            "payload_hash": row.payload_hash,
            "id_frame_key": row.id_frame_key,
            "selfie_frame_key": row.selfie_frame_key,
        },
    )
    return await idv_out(ctx, row, with_frames=False)
