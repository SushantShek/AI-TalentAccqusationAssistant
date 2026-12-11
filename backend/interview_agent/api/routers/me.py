"""Console API: the caller's effective identity and attributes."""

from __future__ import annotations

from fastapi import APIRouter

from interview_agent.api.deps import CtxDep
from interview_agent.api.schemas import MeOut
from interview_agent.config import get_settings

router = APIRouter(tags=["me"])


@router.get("/me", response_model=MeOut)
async def me(ctx: CtxDep) -> MeOut:
    p = ctx.principal
    settings = get_settings()
    return MeOut(
        id=p.id,
        email=p.email,
        roles=p.roles,
        regions=p.regions,
        business_units=p.business_units,
        clearances=[c.value for c in p.clearances],
        assigned_requisitions=p.assigned_requisitions,
        supported_regions=list(settings.supported_regions),
        feature_flags={
            "candidate_create_in_region": settings.feature_candidate_create_in_region,
        },
    )
