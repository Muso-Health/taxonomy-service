from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from taxonomy.application.ports.persistence import Repositories
from taxonomy.infrastructure.persistence.repositories.analysis_profile import (
    SqlAnalysisProfileRepository,
    SqlAnalysisProfileVersionRepository,
)
from taxonomy.infrastructure.persistence.repositories.own_instructions import (
    SqlOwnInstructionsRepository,
    SqlOwnInstructionsVersionRepository,
)
from taxonomy.infrastructure.persistence.repositories.prompt import (
    SqlPromptRepository,
    SqlPromptVersionRepository,
)
from taxonomy.infrastructure.persistence.repositories.taxonomy import SqlTaxonomyRepository
from taxonomy.infrastructure.persistence.repositories.version import (
    SqlTaxonomyVersionRepository,
)


class PostgresPersistence:
    """Writes: one READ COMMITTED transaction, loaded rows locked FOR UPDATE. Reads: a
    read-only REPEATABLE READ transaction (one consistent snapshot)."""

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        readiness_timeout_seconds: float = 2.0,
        on_close: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._engine = engine
        self._readiness_timeout = readiness_timeout_seconds
        self._on_close = on_close or engine.dispose

    @asynccontextmanager
    async def writing(self) -> AsyncIterator[Repositories]:
        async with self._engine.begin() as conn:
            yield Repositories(
                taxonomies=SqlTaxonomyRepository(conn, lock=True),
                versions=SqlTaxonomyVersionRepository(conn, lock=True),
                prompts=SqlPromptRepository(conn, lock=True),
                prompt_versions=SqlPromptVersionRepository(conn, lock=True),
                own_instructions=SqlOwnInstructionsRepository(conn, lock=True),
                own_instructions_versions=SqlOwnInstructionsVersionRepository(conn, lock=True),
                analysis_profiles=SqlAnalysisProfileRepository(conn, lock=True),
                analysis_profile_versions=SqlAnalysisProfileVersionRepository(conn, lock=True),
            )

    @asynccontextmanager
    async def reading(self) -> AsyncIterator[Repositories]:
        async with self._engine.connect() as conn:
            await conn.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            async with conn.begin():
                yield Repositories(
                    taxonomies=SqlTaxonomyRepository(conn),
                    versions=SqlTaxonomyVersionRepository(conn),
                    prompts=SqlPromptRepository(conn),
                    prompt_versions=SqlPromptVersionRepository(conn),
                    own_instructions=SqlOwnInstructionsRepository(conn),
                    own_instructions_versions=SqlOwnInstructionsVersionRepository(conn),
                    analysis_profiles=SqlAnalysisProfileRepository(conn),
                    analysis_profile_versions=SqlAnalysisProfileVersionRepository(conn),
                )

    async def is_reachable(self) -> bool:
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except (OSError, SQLAlchemyError):
            return False
        return True

    async def aclose(self) -> None:
        await self._on_close()
