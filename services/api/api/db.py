"""Async database engine and sessions. One engine per process, reused (CLAUDE §6.6)."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from api.settings import get_settings

# Every query gives up after this long, so a stuck lock cannot hang a request forever
STATEMENT_TIMEOUT_MS = 10_000


def database_url(driver: str = "postgresql+asyncpg") -> URL:
    s = get_settings()
    return URL.create(
        driver,
        username=s.postgres_user,
        password=s.postgres_password,
        host=s.postgres_host,
        port=s.postgres_port,
        database=s.postgres_db,
    )


@lru_cache
def engine() -> AsyncEngine:
    return create_async_engine(
        database_url(),
        pool_size=get_settings().db_pool_size,
        pool_pre_ping=True,
        connect_args={"server_settings": {"statement_timeout": str(STATEMENT_TIMEOUT_MS)}},
    )


@lru_cache
def sessions() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine(), expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, closed afterwards."""
    async with sessions()() as session:
        yield session
