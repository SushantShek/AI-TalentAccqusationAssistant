"""Topic sheet versions and their topics."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from interview_agent.core.models import Topic, TopicSheet
from interview_agent.db.models import RequisitionRow, TopicRow, TopicSheetRow
from interview_agent.db.repositories.base import Repository


def row_to_topic(row: TopicRow) -> Topic:
    return Topic(
        id=row.id,
        name=row.name,
        subtopics=list(row.subtopics or []),
        weight=row.weight,
        must_cover=row.must_cover,
        target_depth=row.target_depth,
        band_notes=row.band_notes,
    )


def row_to_sheet(row: TopicSheetRow) -> TopicSheet:
    return TopicSheet(
        id=row.id,
        requisition_id=row.requisition_id,
        version=row.version,
        topics=[row_to_topic(t) for t in sorted(row.topics, key=lambda t: t.position)],
        source_file_key=row.source_file_key,
        source_format=row.source_format,
        parsed_at=row.parsed_at,
    )


class TopicSheetRepository(Repository):
    async def create_version(
        self,
        requisition: RequisitionRow,
        topics: list[Topic],
        *,
        source_file_key: str | None,
        source_format: str,
        sheet_id: UUID | None = None,
    ) -> TopicSheetRow:
        """Insert the next sheet version for the requisition and make it active."""
        current = (
            await self.session.execute(
                select(func.max(TopicSheetRow.version)).where(
                    TopicSheetRow.requisition_id == requisition.id
                )
            )
        ).scalar_one()
        row = TopicSheetRow(
            requisition_id=requisition.id,
            region=requisition.region,
            version=(current or 0) + 1,
            source_file_key=source_file_key,
            source_format=source_format,
        )
        if sheet_id is not None:
            row.id = sheet_id
        for position, topic in enumerate(topics):
            row.topics.append(
                TopicRow(
                    id=topic.id,
                    position=position,
                    name=topic.name,
                    subtopics=list(topic.subtopics),
                    weight=topic.weight,
                    must_cover=topic.must_cover,
                    target_depth=topic.target_depth,
                    band_notes=topic.band_notes,
                )
            )
        self.session.add(row)
        await self.session.flush()
        requisition.active_topic_sheet_id = row.id
        await self.session.flush()
        return row

    async def get(self, sheet_id: UUID) -> TopicSheetRow | None:
        stmt = (
            select(TopicSheetRow)
            .options(selectinload(TopicSheetRow.topics))
            .where(TopicSheetRow.id == sheet_id)
        )
        return (
            await self.session.execute(self._scoped(stmt, TopicSheetRow.region))
        ).scalar_one_or_none()

    async def list_for_requisition(self, requisition_id: UUID) -> list[TopicSheetRow]:
        stmt = (
            select(TopicSheetRow)
            .options(selectinload(TopicSheetRow.topics))
            .where(TopicSheetRow.requisition_id == requisition_id)
            .order_by(TopicSheetRow.version.desc())
        )
        return list(
            (await self.session.execute(self._scoped(stmt, TopicSheetRow.region))).scalars()
        )

    async def active_for_requisition(self, requisition_id: UUID) -> TopicSheetRow | None:
        sheets = await self.list_for_requisition(requisition_id)
        return sheets[0] if sheets else None
