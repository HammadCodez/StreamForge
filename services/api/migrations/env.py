"""Alembic environment: async engine from the API settings, target = api.models metadata."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from api.db import database_url
from api.models import Base

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name)

target_metadata = Base.metadata


def run_with(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    connectable = create_async_engine(database_url())
    async with connectable.connect() as connection:
        await connection.run_sync(run_with)
    await connectable.dispose()


if context.is_offline_mode():
    context.configure(
        url=database_url().render_as_string(hide_password=False), target_metadata=target_metadata
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
