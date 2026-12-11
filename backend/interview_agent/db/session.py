"""Async engine and session factory built from settings, plus the region scope helper."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from interview_agent.config import Settings, get_settings

_engines: dict[str, AsyncEngine] = {}
_sessionmakers: dict[str, async_sessionmaker[AsyncSession]] = {}


def get_engine(settings: Settings | None = None) -> AsyncEngine:
    """One engine per database URL. Tests use ``NullPool`` so no asyncpg connection outlives
    the event loop of the test that opened it."""
    s = settings or get_settings()
    engine = _engines.get(s.database_url)
    if engine is None:
        kwargs: dict[str, object] = {"pool_pre_ping": True}
        if s.app_env == "test":
            kwargs = {"poolclass": NullPool}
        engine = create_async_engine(s.database_url, **kwargs)
        _engines[s.database_url] = engine
    return engine


def get_sessionmaker(settings: Settings | None = None) -> async_sessionmaker[AsyncSession]:
    s = settings or get_settings()
    maker = _sessionmakers.get(s.database_url)
    if maker is None:
        maker = async_sessionmaker(get_engine(s), expire_on_commit=False)
        _sessionmakers[s.database_url] = maker
    return maker


async def dispose_engines() -> None:
    """Dispose every cached engine (used by Celery tasks after each run and by tests)."""
    engines = list(_engines.values())
    _engines.clear()
    _sessionmakers.clear()
    for engine in engines:
        await engine.dispose()


def region_scope_value(regions: Iterable[str] | None) -> str:
    """Serialise the caller's regions for ``app.regions``: ``global`` disables filtering."""
    if regions is None:
        return ""
    values = [r.strip() for r in regions if r and r.strip()]
    if "global" in values:
        return "global"
    return ",".join(sorted(set(values)))


async def set_region_scope(session: AsyncSession, regions: Iterable[str] | None) -> None:
    """Set the ``app.regions`` Postgres session variable the RLS policies read.

    The value is transaction-local (``set_config(..., true)``) so a pooled connection never
    leaks a previous caller's scope; it is applied on the request's own transaction.
    """
    await session.execute(
        text("SELECT set_config('app.regions', :regions, true)"),
        {"regions": region_scope_value(regions)},
    )


@asynccontextmanager
async def session_scope(settings: Settings | None = None) -> AsyncIterator[AsyncSession]:
    """Unit-of-work session for workers and scripts: commits on success, rolls back on error."""
    maker = get_sessionmaker(settings)
    async with maker() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
