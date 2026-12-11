"""Console API: topic sheet upload (multipart CSV/JSON/DOCX) or manual JSON body."""

from __future__ import annotations

import re
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

from interview_agent.api.deps import CtxDep, await_run, requisition_resource
from interview_agent.api.errors import NotFoundError
from interview_agent.api.schemas import RunStatusOut, TopicSheetManual, TopicSheetOut
from interview_agent.db.repositories.requisitions import RequisitionRepository
from interview_agent.db.repositories.topic_sheets import TopicSheetRepository, row_to_sheet

router = APIRouter(tags=["topic-sheets"])

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str | None, default: str = "upload.bin") -> str:
    cleaned = _SAFE.sub("_", (name or "").strip()).strip("._")
    return cleaned[:120] or default


@router.post(
    "/requisitions/{requisition_id}/topic-sheets",
    response_model=TopicSheetOut,
    status_code=201,
    responses={202: {"model": RunStatusOut}},
)
async def upload_topic_sheet(
    requisition_id: UUID, request: Request, ctx: CtxDep
) -> TopicSheetOut | JSONResponse:
    """Multipart ``file`` (csv/json/docx) is stored in the uploads bucket and parsed by the
    ``topic_sheet.parse`` task; a JSON body ``{"topics": [...]}`` is stored directly."""
    requisition = await RequisitionRepository(ctx.session, ctx.scope).get(requisition_id)
    if requisition is None:
        raise NotFoundError("requisition")
    await ctx.authorize(requisition_resource(requisition), "upload_topic_sheet")
    sheets = TopicSheetRepository(ctx.session, ctx.scope)

    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=422, detail="multipart field 'file' is required")
        data = await upload.read()
        if not data:
            raise HTTPException(status_code=422, detail="empty file")
        filename = safe_filename(upload.filename, "topic-sheet.csv")
        sheet_id = uuid4()
        key = f"topic-sheets/{requisition_id}/{sheet_id}/{filename}"
        await ctx.store.put(
            ctx.settings.s3_uploads_bucket,
            key,
            data,
            content_type=upload.content_type or "application/octet-stream",
        )
        run_id = await ctx.runner.submit(
            "topic_sheet.parse",
            {
                "requisition_id": str(requisition_id),
                "sheet_id": str(sheet_id),
                "bucket": ctx.settings.s3_uploads_bucket,
                "file_key": key,
                "filename": filename,
            },
            idempotency_key=f"topic_sheet.parse:{sheet_id}",
        )
        status = await await_run(ctx.runner, run_id)
        if status.state == "failed":
            raise HTTPException(status_code=422, detail=f"topic sheet parse failed: {status.error}")
        if status.state != "succeeded":
            return JSONResponse(
                status_code=202,
                content=RunStatusOut(run_id=run_id, state=status.state).model_dump(mode="json"),
            )
        row = await sheets.get(sheet_id)
        if row is None:
            raise HTTPException(status_code=500, detail="parsed sheet was not stored")
        source = filename
    else:
        try:
            body = TopicSheetManual.model_validate(await request.json())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not body.topics:
            raise HTTPException(status_code=422, detail="a topic sheet needs at least one topic")
        row = await sheets.create_version(
            requisition, body.topics, source_file_key=None, source_format="manual"
        )
        source = "manual"
    await ctx.record(
        "topic_sheet.upload",
        requisition_resource(requisition),
        details={"sheet_id": str(row.id), "version": row.version, "source": source},
    )
    return TopicSheetOut(**row_to_sheet(row).model_dump())


@router.get("/requisitions/{requisition_id}/topic-sheets", response_model=list[TopicSheetOut])
async def list_topic_sheets(requisition_id: UUID, ctx: CtxDep) -> list[TopicSheetOut]:
    requisition = await RequisitionRepository(ctx.session, ctx.scope).get(requisition_id)
    if requisition is None:
        raise NotFoundError("requisition")
    await ctx.authorize(requisition_resource(requisition), "read")
    rows = await TopicSheetRepository(ctx.session, ctx.scope).list_for_requisition(requisition_id)
    return [TopicSheetOut(**row_to_sheet(r).model_dump()) for r in rows]


@router.get("/topic-sheets/{sheet_id}", response_model=TopicSheetOut)
async def get_topic_sheet(sheet_id: UUID, ctx: CtxDep) -> TopicSheetOut:
    row = await TopicSheetRepository(ctx.session, ctx.scope).get(sheet_id)
    if row is None:
        raise NotFoundError("topic sheet")
    requisition = await RequisitionRepository(ctx.session, ctx.scope).get(row.requisition_id)
    if requisition is None:
        raise NotFoundError("requisition")
    await ctx.authorize(requisition_resource(requisition), "read")
    return TopicSheetOut(**row_to_sheet(row).model_dump())
