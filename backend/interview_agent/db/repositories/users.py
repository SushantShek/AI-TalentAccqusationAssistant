"""Console users synced from OIDC claims; assignments and clearances are managed here."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select

from interview_agent.core.models import Clearance, Principal, Role
from interview_agent.db.models import UserRow
from interview_agent.db.repositories.base import Repository


class UserRepository(Repository):
    async def get_by_subject(self, subject: str) -> UserRow | None:
        stmt = select(UserRow).where(UserRow.oidc_subject == subject)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_email(self, email: str) -> UserRow | None:
        stmt = select(UserRow).where(UserRow.email == email.lower())
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get(self, user_id: UUID) -> UserRow | None:
        return await self.session.get(UserRow, user_id)

    async def list_all(self, limit: int = 200) -> list[UserRow]:
        stmt = select(UserRow).order_by(UserRow.created_at).limit(limit)
        return list((await self.session.execute(stmt)).scalars())

    async def upsert(
        self,
        *,
        email: str | None,
        oidc_subject: str | None = None,
        display_name: str | None = None,
        roles: list[str] | None = None,
        regions: list[str] | None = None,
        business_units: list[str] | None = None,
        clearances: list[str] | None = None,
        assigned_requisitions: list[UUID] | None = None,
    ) -> UserRow:
        row = None
        if oidc_subject:
            row = await self.get_by_subject(oidc_subject)
        if row is None and email:
            row = await self.get_by_email(email)
        if row is None:
            row = UserRow(email=email.lower() if email else None, oidc_subject=oidc_subject)
            self.session.add(row)
        if oidc_subject and not row.oidc_subject:
            row.oidc_subject = oidc_subject
        if display_name is not None:
            row.display_name = display_name
        if roles is not None:
            row.roles = roles
        if regions is not None:
            row.regions = regions
        if business_units is not None:
            row.business_units = business_units
        if clearances is not None:
            row.clearances = clearances
        if assigned_requisitions is not None:
            row.assigned_requisitions = assigned_requisitions
        await self.session.flush()
        return row

    async def sync_from_claims(
        self, principal: Principal, *, display_name: str | None = None
    ) -> UserRow:
        """Create or refresh the user row from token claims; DB-managed attributes win."""
        return await self.upsert(
            email=principal.email,
            oidc_subject=principal.id,
            display_name=display_name,
            roles=[r.value for r in principal.roles],
            regions=principal.regions,
            business_units=principal.business_units,
        )

    @staticmethod
    def merge_into_principal(principal: Principal, row: UserRow | None) -> Principal:
        """Add DB-managed attributes (clearances, assignments) to a token-derived principal."""
        if row is None:
            return principal
        clearances = {c.value for c in principal.clearances}
        clearances.update(c for c in row.clearances if c in Clearance.__members__.values())
        roles = {r.value for r in principal.roles}
        roles.update(r for r in row.roles if r in Role.__members__.values())
        regions = list(dict.fromkeys([*principal.regions, *row.regions]))
        bus = list(dict.fromkeys([*principal.business_units, *row.business_units]))
        assigned = list(
            dict.fromkeys([*principal.assigned_requisitions, *row.assigned_requisitions])
        )
        return principal.model_copy(
            update={
                "roles": [Role(r) for r in sorted(roles)],
                "regions": regions,
                "business_units": bus,
                "clearances": [Clearance(c) for c in sorted(clearances)],
                "assigned_requisitions": assigned,
            }
        )
