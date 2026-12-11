"""Console API: requisitions."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from interview_agent.api.authz import ResourceRef
from interview_agent.api.deps import CtxDep, requisition_resource
from interview_agent.api.errors import NotFoundError
from interview_agent.api.schemas import RequisitionCreate, RequisitionOut
from interview_agent.core.models import Requisition
from interview_agent.db.models import RequisitionRow
from interview_agent.db.repositories.requisitions import RequisitionRepository, row_to_requisition

router = APIRouter(prefix="/requisitions", tags=["requisitions"])


async def requisition_out(ctx: CtxDep, row: RequisitionRow) -> RequisitionOut:
    count = await RequisitionRepository(ctx.session, ctx.scope).interview_count(row.id)
    return RequisitionOut(
        **row_to_requisition(row).model_dump(),
        active_topic_sheet_id=row.active_topic_sheet_id,
        interview_count=count,
    )


@router.post("", response_model=RequisitionOut, status_code=201)
async def create_requisition(body: RequisitionCreate, ctx: CtxDep) -> RequisitionOut:
    resource = ResourceRef(
        kind="requisition", id="new", region=body.region.value, business_unit=body.business_unit
    )
    await ctx.authorize(resource, "create")
    data = body.model_dump(exclude_none=True)
    requisition = Requisition(owner_id=ctx.actor_uuid, **data)
    row = await RequisitionRepository(ctx.session, ctx.scope).create(requisition)
    await ctx.record("requisition.create", requisition_resource(row), details={"band": row.band})
    return await requisition_out(ctx, row)


@router.get("", response_model=list[RequisitionOut])
async def list_requisitions(
    ctx: CtxDep,
    status: Annotated[str | None, Query()] = None,
    business_unit: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[RequisitionOut]:
    rows = await RequisitionRepository(ctx.session, ctx.scope).list_all(
        status=status, business_unit=business_unit, limit=limit
    )
    allowed = await ctx.filter_allowed([(requisition_resource(r), r) for r in rows], "read")
    return [await requisition_out(ctx, r) for r in allowed]


@router.get("/{requisition_id}", response_model=RequisitionOut)
async def get_requisition(requisition_id: UUID, ctx: CtxDep) -> RequisitionOut:
    row = await RequisitionRepository(ctx.session, ctx.scope).get(requisition_id)
    if row is None:
        raise NotFoundError("requisition")
    await ctx.authorize(requisition_resource(row), "read")
    return await requisition_out(ctx, row)


@router.post("/{requisition_id}/close", response_model=RequisitionOut)
async def close_requisition(requisition_id: UUID, ctx: CtxDep) -> RequisitionOut:
    row = await RequisitionRepository(ctx.session, ctx.scope).get(requisition_id)
    if row is None:
        raise NotFoundError("requisition")
    await ctx.authorize(requisition_resource(row), "close")
    row.status = "closed"
    await ctx.session.flush()
    await ctx.record("requisition.close", requisition_resource(row))
    return await requisition_out(ctx, row)
