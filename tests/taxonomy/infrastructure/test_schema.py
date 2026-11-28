"""What only the database guarantees, beyond the domain (concurrent writers, raw SQL)."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from taxonomy.domain.model.version import TaxonomyVersion
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.taxonomy.domain.builders import NOW, a_taxonomy

pytestmark = pytest.mark.integration


async def _draft(engine: AsyncEngine) -> TaxonomyVersion:
    taxonomy = a_taxonomy(slug=None)
    draft = TaxonomyVersion.first_draft(id=uuid4(), taxonomy_id=taxonomy.id, now=NOW)
    draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    async with PostgresPersistence(engine).writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(draft)
    return draft


async def test_a_term_code_is_unique_within_a_version(db_engine: AsyncEngine) -> None:
    draft = await _draft(db_engine)
    with pytest.raises(IntegrityError, match="uq_term_taxonomy_version_id_code"):
        async with db_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO term (id, taxonomy_version_id, code, position, fields) "
                    "VALUES (:id, :v, 'A', 1, '[]')"
                ),
                {"id": uuid4(), "v": draft.id},
            )


async def test_a_parent_belongs_to_the_same_version(db_engine: AsyncEngine) -> None:
    first, second = await _draft(db_engine), await _draft(db_engine)
    with pytest.raises(IntegrityError):
        async with db_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO term (id, taxonomy_version_id, parent_id, code, position, fields)"
                    " VALUES (:id, :v, :p, 'B', 0, '[]')"
                ),
                {"id": uuid4(), "v": second.id, "p": first.terms[0].id},
            )


async def test_the_active_version_belongs_to_the_taxonomy(db_engine: AsyncEngine) -> None:
    first, second = await _draft(db_engine), await _draft(db_engine)
    async with db_engine.begin() as conn:
        await conn.execute(
            text("UPDATE taxonomy SET active_version_id = :v WHERE id = :t"),
            {"v": first.id, "t": first.taxonomy_id},
        )
    with pytest.raises(IntegrityError):
        async with db_engine.begin() as conn:
            await conn.execute(
                text("UPDATE taxonomy SET active_version_id = :v WHERE id = :t"),
                {"v": second.id, "t": first.taxonomy_id},
            )


async def test_fields_are_stored_as_a_jsonb_list(db_engine: AsyncEngine) -> None:
    draft = await _draft(db_engine)
    async with db_engine.connect() as conn:
        kind = await conn.scalar(
            text("SELECT jsonb_typeof(fields) FROM term WHERE taxonomy_version_id = :v"),
            {"v": draft.id},
        )
    assert kind == "array"
