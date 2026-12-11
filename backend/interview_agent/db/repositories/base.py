"""Shared repository plumbing: region scoping applied to every statement."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, TypeVar

from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession

from interview_agent.db.base import Base

RowT = TypeVar("RowT", bound=Base)
SelectT = TypeVar("SelectT", bound=Select[Any])


class RegionScope:
    """The caller's regions. ``None`` or ``global`` means unrestricted (service, workers)."""

    __slots__ = ("regions",)

    def __init__(self, regions: Iterable[str] | None) -> None:
        values = None if regions is None else [r for r in regions if r]
        self.regions: frozenset[str] | None = (
            None if values is None or "global" in values else frozenset(values)
        )

    @classmethod
    def unrestricted(cls) -> RegionScope:
        return cls(None)

    @property
    def is_global(self) -> bool:
        return self.regions is None

    def allows(self, region: str) -> bool:
        return self.regions is None or region in self.regions

    def apply(self, stmt: SelectT, region_column: Any) -> SelectT:
        if self.regions is None:
            return stmt
        return stmt.where(region_column.in_(sorted(self.regions)))


class Repository:
    def __init__(self, session: AsyncSession, scope: RegionScope | None = None) -> None:
        self.session = session
        self.scope = scope or RegionScope.unrestricted()

    def _scoped(self, stmt: SelectT, region_column: Any) -> SelectT:
        return self.scope.apply(stmt, region_column)
