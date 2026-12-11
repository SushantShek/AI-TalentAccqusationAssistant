"""Candidates and parsed resume profiles."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from interview_agent.core.models import Candidate, Region, ResumeClaim, ResumeProfile, utcnow
from interview_agent.db.models import CandidateRow, ResumeProfileRow
from interview_agent.db.repositories.base import Repository


def row_to_candidate(row: CandidateRow) -> Candidate:
    return Candidate(
        id=row.id,
        region=Region(row.region),
        full_name=row.full_name,
        email=row.email,
        phone=row.phone,
        resume_file_key=row.resume_file_key,
        stated_years=row.stated_years,
        created_at=row.created_at,
    )


def row_to_profile(row: ResumeProfileRow) -> ResumeProfile:
    return ResumeProfile(
        candidate_id=row.candidate_id,
        stated_years=row.stated_years,
        claims=[ResumeClaim.model_validate(c) for c in row.claims or []],
        summary=row.summary,
        parsed_at=row.parsed_at,
    )


class CandidateRepository(Repository):
    async def create(self, candidate: Candidate) -> CandidateRow:
        row = CandidateRow(
            id=candidate.id,
            region=candidate.region.value,
            full_name=candidate.full_name,
            email=candidate.email,
            phone=candidate.phone,
            resume_file_key=candidate.resume_file_key,
            stated_years=candidate.stated_years,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get(self, candidate_id: UUID) -> CandidateRow | None:
        stmt = select(CandidateRow).where(CandidateRow.id == candidate_id)
        return (
            await self.session.execute(self._scoped(stmt, CandidateRow.region))
        ).scalar_one_or_none()

    async def find_by_email(self, email: str, region: str) -> CandidateRow | None:
        stmt = select(CandidateRow).where(
            CandidateRow.email == email, CandidateRow.region == region
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def get_profile(self, candidate_id: UUID) -> ResumeProfileRow | None:
        stmt = select(ResumeProfileRow).where(ResumeProfileRow.candidate_id == candidate_id)
        return (
            await self.session.execute(self._scoped(stmt, ResumeProfileRow.region))
        ).scalar_one_or_none()

    async def upsert_profile(
        self, candidate: CandidateRow, profile: ResumeProfile
    ) -> ResumeProfileRow:
        row = await self.get_profile(candidate.id)
        claims = [c.model_dump(mode="json") for c in profile.claims]
        if row is None:
            row = ResumeProfileRow(
                candidate_id=candidate.id,
                region=candidate.region,
                stated_years=profile.stated_years,
                claims=claims,
                summary=profile.summary,
            )
            self.session.add(row)
        else:
            row.stated_years = profile.stated_years
            row.claims = claims
            row.summary = profile.summary
            row.parsed_at = utcnow()
        if profile.stated_years is not None:
            candidate.stated_years = profile.stated_years
        await self.session.flush()
        return row
