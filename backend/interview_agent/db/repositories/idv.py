"""Identity-verification checks."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from interview_agent.core.models import IdvCheck, IdvVerdictKind
from interview_agent.db.models import IdvCheckRow, InterviewRow
from interview_agent.db.repositories.base import Repository


def row_to_idv(row: IdvCheckRow) -> IdvCheck:
    return IdvCheck(
        id=row.id,
        interview_id=row.interview_id,
        attempt=row.attempt,
        provider=row.provider,
        verdict=IdvVerdictKind(row.verdict),
        reason_codes=list(row.reason_codes or []),
        match_score=row.match_score,
        id_frame_key=row.id_frame_key,
        selfie_frame_key=row.selfie_frame_key,
        payload_hash=row.payload_hash,
        reviewer_decision=row.reviewer_decision,
        reviewer_id=row.reviewer_id,
        created_at=row.created_at,
    )


class IdvRepository(Repository):
    async def add(self, interview: InterviewRow, check: IdvCheck) -> IdvCheckRow:
        row = IdvCheckRow(
            id=check.id,
            interview_id=interview.id,
            region=interview.region,
            attempt=check.attempt,
            provider=check.provider,
            verdict=check.verdict.value,
            reason_codes=list(check.reason_codes),
            match_score=check.match_score,
            id_frame_key=check.id_frame_key,
            selfie_frame_key=check.selfie_frame_key,
            payload_hash=check.payload_hash,
            reviewer_decision=check.reviewer_decision,
            reviewer_id=check.reviewer_id,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_all(self, interview_id: UUID) -> list[IdvCheckRow]:
        stmt = (
            select(IdvCheckRow)
            .where(IdvCheckRow.interview_id == interview_id)
            .order_by(IdvCheckRow.attempt.desc(), IdvCheckRow.created_at.desc())
        )
        return list((await self.session.execute(self._scoped(stmt, IdvCheckRow.region))).scalars())

    async def latest(self, interview_id: UUID, *, for_update: bool = False) -> IdvCheckRow | None:
        stmt = (
            select(IdvCheckRow)
            .where(IdvCheckRow.interview_id == interview_id)
            .order_by(IdvCheckRow.attempt.desc(), IdvCheckRow.created_at.desc())
            .limit(1)
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (
            await self.session.execute(self._scoped(stmt, IdvCheckRow.region))
        ).scalar_one_or_none()

    @staticmethod
    def is_resolved(row: IdvCheckRow | None) -> bool:
        """An IDV check is resolved for publishing only when a human confirmed it."""
        return row is not None and row.reviewer_decision == "confirmed"

    @staticmethod
    def blocks_report(row: IdvCheckRow | None) -> bool:
        """Report drafts are BLOCKED while a non-pass verdict awaits a human decision."""
        if row is None:
            return True
        if row.reviewer_decision is not None:
            return row.reviewer_decision == "rejected"
        return row.verdict != IdvVerdictKind.PASS.value
