"""Requisition persistence."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select

from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import Region, Requisition, RequisitionStatus
from interview_agent.db.models import InterviewRow, RequisitionRow
from interview_agent.db.repositories.base import Repository


def row_to_requisition(row: RequisitionRow) -> Requisition:
    return Requisition(
        id=row.id,
        title=row.title,
        band=ExperienceBand(row.band),
        business_unit=row.business_unit,
        region=Region(row.region),
        status=RequisitionStatus(row.status),
        owner_id=row.owner_id,
        closing_script=row.closing_script,
        created_at=row.created_at,
    )


class RequisitionRepository(Repository):
    async def create(self, requisition: Requisition) -> RequisitionRow:
        row = RequisitionRow(
            id=requisition.id,
            title=requisition.title,
            band=requisition.band.value,
            business_unit=requisition.business_unit,
            region=requisition.region.value,
            status=requisition.status.value,
            owner_id=requisition.owner_id,
            closing_script=requisition.closing_script,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get(self, requisition_id: UUID) -> RequisitionRow | None:
        stmt = select(RequisitionRow).where(RequisitionRow.id == requisition_id)
        return (
            await self.session.execute(self._scoped(stmt, RequisitionRow.region))
        ).scalar_one_or_none()

    async def list_all(
        self, *, status: str | None = None, business_unit: str | None = None, limit: int = 100
    ) -> list[RequisitionRow]:
        stmt = select(RequisitionRow).order_by(RequisitionRow.created_at.desc()).limit(limit)
        if status:
            stmt = stmt.where(RequisitionRow.status == status)
        if business_unit:
            stmt = stmt.where(RequisitionRow.business_unit == business_unit)
        return list(
            (await self.session.execute(self._scoped(stmt, RequisitionRow.region))).scalars()
        )

    async def interview_count(self, requisition_id: UUID) -> int:
        stmt = select(func.count(InterviewRow.id)).where(
            InterviewRow.requisition_id == requisition_id
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def find_by_title(
        self, *, title: str, business_unit: str, region: str
    ) -> RequisitionRow | None:
        stmt = select(RequisitionRow).where(
            RequisitionRow.title == title,
            RequisitionRow.business_unit == business_unit,
            RequisitionRow.region == region,
        )
        return (await self.session.execute(stmt)).scalars().first()
