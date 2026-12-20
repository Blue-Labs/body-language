"""SQLAlchemy 2.0 AsyncEngine and AsyncSession factory."""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from body_language.core.config import get_bootstrap_settings


def build_async_engine(database_url: str | None = None) -> AsyncEngine:
    dsn = database_url or get_bootstrap_settings().database_url
    return create_async_engine(
        dsn,
        echo=False,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
    )


def build_session_factory(
    engine: AsyncEngine | None = None,
) -> async_sessionmaker[AsyncSession]:
    eng = engine or build_async_engine()
    return async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)


async def get_db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session
