"""Alembic migration environment (async-compatible).

Reads the connection URL from the DATABASE_URL environment variable (an asyncpg URL, e.g.
``postgresql+asyncpg://user:pass@host:5432/db``). Falls back to ``sqlalchemy.url`` in
alembic.ini only if the env var is unset.
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

database_url = os.environ.get("DATABASE_URL")
if not database_url and not config.get_main_option("sqlalchemy.url"):
    # Fall back to the application settings (which also read ``.env``) so ``alembic upgrade
    # head`` works without exporting DATABASE_URL first.
    from interview_agent.config import get_settings

    database_url = get_settings().database_url
if database_url:
    config.set_main_option("sqlalchemy.url", database_url)

# Import the models module so every table is registered on the metadata before Alembic
# compares or runs migrations.
import interview_agent.db.models  # noqa: E402,F401
from interview_agent.db.base import Base  # noqa: E402

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emit SQL without a live DB connection)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an async engine and run migrations through a sync-bridged connection."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode against a live database."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
