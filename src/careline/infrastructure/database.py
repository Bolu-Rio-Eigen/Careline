from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


@dataclass(frozen=True, slots=True)
class Database:
    """Manage the SQLAlchemy async engine and the session factory for one process."""

    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]

    @classmethod
    def connect(
        cls,
        database_url: str,
        *,
        pool_size: int,
        max_overflow: int,
        pool_timeout: float,
        connect_timeout_seconds: float,
    ) -> Database:
        """Open the engine and keep committed ORM objects readable inside their session.

        Args:
            database_url: SQLAlchemy async URL, SQLite locally or Postgres in production
            pool_size: Connections kept open
            max_overflow: Extra connections allowed under load
            pool_timeout: Seconds to wait for a free connection
            connect_timeout_seconds: Seconds to wait when opening a Postgres connection
        """

        connect_args: dict[str, object] = {}
        if database_url.startswith("postgresql"):
            connect_args["timeout"] = connect_timeout_seconds
        engine = create_async_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            connect_args=connect_args,
        )
        return cls(engine=engine, sessions=async_sessionmaker(engine, expire_on_commit=False))

    async def close(self) -> None:
        """Dispose of the SQLAlchemy connection pool."""

        await self.engine.dispose()
