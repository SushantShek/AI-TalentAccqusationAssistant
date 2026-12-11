"""Console API: candidates and resume upload."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile as StarletteUploadFile

from interview_agent.api.authz import ResourceRef
from interview_agent.api.deps import Ctx, CtxDep, await_run
from interview_agent.api.errors import NotFoundError
from interview_agent.api.routers.topic_sheets import safe_filename
from interview_agent.api.schemas import (
    CandidateCreate,
    CandidateOut,
    ResumeProfileOut,
    RunStatusOut,
)
from interview_agent.core.models import Candidate
from interview_agent.db.models import CandidateRow
from interview_agent.db.repositories.candidates import (
    CandidateRepository,
    row_to_candidate,
    row_to_profile,
)

router = APIRouter(prefix="/candidates", tags=["candidates"])


def candidate_resource(row: CandidateRow, business_unit: str = "") -> ResourceRef:
    # Candidates are not tied to one requisition; business unit scope is checked on the
    # interview instead. Recruiters see candidates of their regions.
    return ResourceRef(
        kind="candidate", id=str(row.id), region=row.region, business_unit=business_unit
    )


async def _candidate_out(ctx: Ctx, row: CandidateRow) -> CandidateOut:
    profile = await CandidateRepository(ctx.session, ctx.scope).get_profile(row.id)
    return CandidateOut(**row_to_candidate(row).model_dump(), resume_parsed=profile is not None)


async def _parse_resume(
    ctx: Ctx, row: CandidateRow, data: bytes, filename: str, content_type: str
) -> ResumeProfileOut | JSONResponse:
    key = f"resumes/{row.id}/{uuid4()}/{filename}"
    await ctx.store.put(ctx.settings.s3_uploads_bucket, key, data, content_type=content_type)
    row.resume_file_key = key
    await ctx.session.flush()
    await ctx.commit()  # the parse task reads the candidate in its own session
    run_id = await ctx.runner.submit(
        "resume.parse",
        {
            "candidate_id": str(row.id),
            "bucket": ctx.settings.s3_uploads_bucket,
            "file_key": key,
            "filename": filename,
        },
        idempotency_key=f"resume.parse:{row.id}:{key}",
    )
    status = await await_run(ctx.runner, run_id)
    if status.state == "failed":
        raise HTTPException(status_code=422, detail=f"resume parse failed: {status.error}")
    if status.state != "succeeded":
        return JSONResponse(
            status_code=202,
            content=RunStatusOut(run_id=run_id, state=status.state).model_dump(mode="json"),
        )
    profile = await CandidateRepository(ctx.session, ctx.scope).get_profile(row.id)
    if profile is None:
        raise HTTPException(status_code=500, detail="parsed resume profile was not stored")
    await ctx.record(
        "resume.upload",
        candidate_resource(row),
        details={"file_key": key, "claims": len(profile.claims or [])},
    )
    return ResumeProfileOut(**row_to_profile(profile).model_dump())


@router.post(
    "", response_model=CandidateOut, status_code=201, responses={202: {"model": RunStatusOut}}
)
async def create_candidate(request: Request, ctx: CtxDep) -> CandidateOut | JSONResponse:
    """JSON body (``CandidateCreate``) or multipart form with the same fields plus ``resume``."""
    content_type = request.headers.get("content-type", "")
    resume: StarletteUploadFile | None = None
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        fields = {k: v for k, v in form.items() if isinstance(v, str) and v != ""}
        try:
            body = CandidateCreate.model_validate(fields)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        upload = form.get("resume") or form.get("file")
        if isinstance(upload, StarletteUploadFile):
            resume = upload
    else:
        try:
            body = CandidateCreate.model_validate(await request.json())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    resource = ResourceRef(kind="candidate", id="new", region=body.region.value)
    await ctx.authorize(resource, "create")
    repo = CandidateRepository(ctx.session, ctx.scope)
    row = await repo.create(Candidate(**body.model_dump()))
    await ctx.record("candidate.create", candidate_resource(row))
    if resume is not None:
        data = await resume.read()
        if data:
            await ctx.authorize(candidate_resource(row), "upload_resume")
            result = await _parse_resume(
                ctx,
                row,
                data,
                safe_filename(resume.filename, "resume.pdf"),
                resume.content_type or "application/octet-stream",
            )
            if isinstance(result, JSONResponse):
                return result
            await ctx.session.refresh(row)  # the parse task updated the row elsewhere
    return await _candidate_out(ctx, row)


@router.get("", response_model=list[CandidateOut])
async def list_candidates(ctx: CtxDep) -> list[CandidateOut]:
    from sqlalchemy import select

    stmt = select(CandidateRow).order_by(CandidateRow.created_at.desc()).limit(200)
    rows = list((await ctx.session.execute(ctx.scope.apply(stmt, CandidateRow.region))).scalars())
    allowed = await ctx.filter_allowed([(candidate_resource(r), r) for r in rows], "read")
    return [await _candidate_out(ctx, r) for r in allowed]


@router.get("/{candidate_id}", response_model=CandidateOut)
async def get_candidate(candidate_id: UUID, ctx: CtxDep) -> CandidateOut:
    row = await CandidateRepository(ctx.session, ctx.scope).get(candidate_id)
    if row is None:
        raise NotFoundError("candidate")
    await ctx.authorize(candidate_resource(row), "read")
    return await _candidate_out(ctx, row)


@router.post(
    "/{candidate_id}/resume",
    response_model=ResumeProfileOut,
    status_code=201,
    responses={202: {"model": RunStatusOut}},
)
async def upload_resume(
    candidate_id: UUID, ctx: CtxDep, file: Annotated[UploadFile, File()]
) -> ResumeProfileOut | JSONResponse:
    row = await CandidateRepository(ctx.session, ctx.scope).get(candidate_id)
    if row is None:
        raise NotFoundError("candidate")
    await ctx.authorize(candidate_resource(row), "upload_resume")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="empty file")
    return await _parse_resume(
        ctx,
        row,
        data,
        safe_filename(file.filename, "resume.pdf"),
        file.content_type or "application/octet-stream",
    )


@router.get("/{candidate_id}/resume", response_model=ResumeProfileOut)
async def get_resume_profile(candidate_id: UUID, ctx: CtxDep) -> ResumeProfileOut:
    repo = CandidateRepository(ctx.session, ctx.scope)
    row = await repo.get(candidate_id)
    if row is None:
        raise NotFoundError("candidate")
    await ctx.authorize(candidate_resource(row), "read")
    profile = await repo.get_profile(candidate_id)
    if profile is None:
        raise NotFoundError("resume profile")
    return ResumeProfileOut(**row_to_profile(profile).model_dump())
