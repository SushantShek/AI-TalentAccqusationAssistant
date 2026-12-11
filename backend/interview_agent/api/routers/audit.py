"""Console API: audit log for compliance."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from sqlalchemy import select

from interview_agent.api.authz import ResourceRef
from interview_agent.api.deps import CtxDep
from interview_agent.api.errors import ForbiddenError
from interview_agent.api.schemas import AuditChainOut, AuditEventOut
from interview_agent.core.models import Region
from interview_agent.db.audit import verify_chain
from interview_agent.db.models import AuditEventRow

router = APIRouter(prefix="/audit", tags=["audit"])


async def _allowed_regions(ctx: CtxDep, requested: str | None) -> list[str] | None:
    """Authorize ``audit_event.read`` per region; returns None for unrestricted (global)."""
    if requested:
        await ctx.authorize(ResourceRef(kind="audit_event", id=requested, region=requested), "read")
        return [requested]
    if ctx.principal.is_global:
        await ctx.authorize(ResourceRef(kind="audit_event", id="global", region="global"), "read")
        return None
    allowed = [
        region
        for region in ctx.principal.regions
        if await ctx.is_allowed(ResourceRef(kind="audit_event", id=region, region=region), "read")
    ]
    if not allowed:
        raise ForbiddenError("read on audit_event denied")
    return allowed


def _to_out(row: AuditEventRow) -> AuditEventOut:
    return AuditEventOut(
        id=row.id,
        occurred_at=row.occurred_at,
        actor_id=row.actor_id,
        action=row.action,
        resource_type=row.resource_type,
        resource_id=row.resource_id,
        region=Region(row.region) if row.region in {r.value for r in Region} else None,
        decision=row.decision,
        details=row.details or {},
        hash=row.hash,
    )


@router.get("", response_model=list[AuditEventOut])
async def list_audit_events(
    ctx: CtxDep,
    region: Annotated[str | None, Query()] = None,
    resource_type: Annotated[str | None, Query()] = None,
    resource_id: Annotated[str | None, Query()] = None,
    actor_id: Annotated[str | None, Query()] = None,
    action: Annotated[
        str | None, Query(description="exact action or prefix ending with '*'")
    ] = None,
    since: Annotated[datetime | None, Query()] = None,
    until: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[AuditEventOut]:
    regions = await _allowed_regions(ctx, region)
    stmt = select(AuditEventRow).order_by(AuditEventRow.seq.desc()).limit(limit)
    if regions is not None:
        stmt = stmt.where(AuditEventRow.region.in_(regions))
    if resource_type:
        stmt = stmt.where(AuditEventRow.resource_type == resource_type)
    if resource_id:
        stmt = stmt.where(AuditEventRow.resource_id == resource_id)
    if actor_id:
        stmt = stmt.where(AuditEventRow.actor_id == actor_id)
    if action:
        if action.endswith("*"):
            stmt = stmt.where(AuditEventRow.action.like(action[:-1] + "%"))
        else:
            stmt = stmt.where(AuditEventRow.action == action)
    if since:
        stmt = stmt.where(AuditEventRow.occurred_at >= since)
    if until:
        stmt = stmt.where(AuditEventRow.occurred_at <= until)
    rows = (await ctx.session.execute(stmt)).scalars()
    return [_to_out(r) for r in rows]


@router.get("/verify", response_model=AuditChainOut)
async def verify_audit_chain(ctx: CtxDep) -> AuditChainOut:
    await _allowed_regions(ctx, None)
    result = await verify_chain(ctx.session)
    await ctx.record(
        "audit.verify",
        resource_type="audit_event",
        resource_id="chain",
        details={
            "ok": result.ok,
            "checked": result.checked,
            "broken_at": str(result.broken_at) if result.broken_at else None,
        },
    )
    return AuditChainOut(ok=result.ok, checked=result.checked, broken_at=result.broken_at)


@router.get("/events/{event_id}", response_model=AuditEventOut)
async def get_audit_event(event_id: UUID, ctx: CtxDep) -> AuditEventOut:
    regions = await _allowed_regions(ctx, None)
    row = await ctx.session.get(AuditEventRow, event_id)
    if row is None or (regions is not None and row.region not in regions):
        from interview_agent.api.errors import NotFoundError

        raise NotFoundError("audit event")
    return _to_out(row)
