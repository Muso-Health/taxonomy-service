from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

if TYPE_CHECKING:
    from config.settings import Settings


def build_engine(settings: Settings) -> AsyncEngine:
    if not settings.database_url:
        raise ValueError("Set TAXONOMY_DATABASE_URL")
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
    )
