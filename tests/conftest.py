"""The integration tier: a PostgreSQL 14 from TEST_DATABASE_URL (a THROWAWAY database: its
schema is dropped and rebuilt) or, without it, a testcontainers postgres:14."""

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
POSTGRES_IMAGE = "postgres:14"


def alembic_config(url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        yield url
        return
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(POSTGRES_IMAGE, driver="asyncpg") as container:
        yield container.get_connection_url()


def _upgrade(url: str, revision: str = "head") -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TAXONOMY_DATABASE_URL", url)
        command.upgrade(alembic_config(url), revision)


def _downgrade(url: str, revision: str = "base") -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TAXONOMY_DATABASE_URL", url)
        command.downgrade(alembic_config(url), revision)


@pytest.fixture(scope="session")
def migrated_url(postgres_url: str) -> str:
    _downgrade(postgres_url)
    _upgrade(postgres_url)
    return postgres_url


@pytest.fixture(scope="session")
async def session_engine(migrated_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_url, pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


# Every application table, children first. A table no migration has created yet is skipped.
RESET = [
    "analysis_profile_validation_signature",
    "analysis_profile_validation_stage",
    "analysis_profile_version",
    "analysis_profile",
    "own_instructions_validation_signature",
    "own_instructions_validation_stage",
    "own_instructions_version",
    "own_instructions",
    "prompt_validation_signature",
    "prompt_validation_stage",
    "prompt_version",
    "prompt",
    "validation_signature",
    "validation_stage",
    "term",
    "taxonomy_country",
    "taxonomy_version",
    "taxonomy",
]


@pytest.fixture
async def db_engine(session_engine: AsyncEngine) -> AsyncEngine:
    """The migrated database, emptied."""
    async with session_engine.begin() as conn:
        for parent in ("taxonomy", "prompt", "own_instructions", "analysis_profile"):
            if await conn.scalar(text(f"SELECT to_regclass('public.{parent}')")) is not None:
                # The active-version pointer references a version: cleared before versions go.
                await conn.execute(text(f"UPDATE {parent} SET active_version_id = NULL"))
        for table in RESET:
            if await conn.scalar(text(f"SELECT to_regclass('public.{table}')")) is not None:
                await conn.execute(text(f"DELETE FROM {table}"))
    return session_engine
