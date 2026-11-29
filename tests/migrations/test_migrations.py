import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import _downgrade, _upgrade

pytestmark = pytest.mark.integration


async def _server_version(url: str) -> int:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return int(await conn.scalar(text("SHOW server_version_num")) or 0)
    finally:
        await engine.dispose()


async def test_the_suite_runs_on_postgres_14(postgres_url: str) -> None:
    assert 140000 <= await _server_version(postgres_url) < 150000


def test_migrations_upgrade_downgrade_and_upgrade_again(migrated_url: str) -> None:
    _downgrade(migrated_url)
    _upgrade(migrated_url)


async def test_the_migrated_schema_matches_the_tables(migrated_url: str) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from taxonomy.infrastructure.persistence.schema import metadata

    engine = create_async_engine(migrated_url)
    try:
        async with engine.connect() as conn:
            diff = await conn.run_sync(
                lambda sync: compare_metadata(
                    MigrationContext.configure(sync, opts={"compare_type": True}), metadata
                )
            )
    finally:
        await engine.dispose()
    assert diff == []


def test_per_parent_term_codes_migrate_over_existing_terms(migrated_url: str) -> None:
    """0004 over terms written under the per-version rule (globally unique codes), and back."""
    import asyncio
    from uuid import uuid4

    from taxonomy.domain.model.version import TaxonomyVersion
    from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
    from tests.taxonomy.domain.builders import NOW, a_taxonomy

    async def write() -> TaxonomyVersion:
        engine = create_async_engine(migrated_url)
        try:
            taxonomy = a_taxonomy(slug=None)
            draft = TaxonomyVersion.first_draft(id=uuid4(), taxonomy_id=taxonomy.id, now=NOW)
            a = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
            draft.add_term(id=uuid4(), code="A1", parent_id=a.id, fields=[])
            async with PostgresPersistence(engine).writing() as repos:
                await repos.taxonomies.add(taxonomy)
                await repos.versions.add(draft)
            return draft
        finally:
            await engine.dispose()

    async def codes(version_id: object) -> list[str]:
        engine = create_async_engine(migrated_url)
        try:
            async with engine.connect() as conn:
                rows = await conn.scalars(
                    text("SELECT code FROM term WHERE taxonomy_version_id = :v ORDER BY code"),
                    {"v": version_id},
                )
                return list(rows)
        finally:
            await engine.dispose()

    draft = asyncio.run(write())
    _downgrade(migrated_url, "0003")
    assert asyncio.run(codes(draft.id)) == ["A", "A1"]
    _upgrade(migrated_url)
    assert asyncio.run(codes(draft.id)) == ["A", "A1"]


def test_signatures_written_before_display_names_read_with_none(migrated_url: str) -> None:
    """0005 over a signature stored without a name, and back: the read does not fail."""
    import asyncio
    from uuid import uuid4

    from taxonomy.domain.model.version import TaxonomyVersion
    from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
    from tests.taxonomy.domain.builders import NOW, a_taxonomy

    taxonomy = a_taxonomy(slug=None, required_signatures=2)

    async def write_old() -> None:
        engine = create_async_engine(migrated_url)
        try:
            draft = TaxonomyVersion.first_draft(id=uuid4(), taxonomy_id=taxonomy.id, now=NOW)
            async with PostgresPersistence(engine).writing() as repos:
                await repos.taxonomies.add(taxonomy)
                await repos.versions.add(draft)
            async with engine.begin() as conn:
                stage_id = uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO validation_stage (id, taxonomy_version_id, role, team_id, "
                        "countries, required_signatures, opened_at) VALUES "
                        "(:id, :v, 'content_owner', :team, '{}', 2, :now)"
                    ),
                    {
                        "id": stage_id,
                        "v": draft.id,
                        "team": taxonomy.content_owner_team_id,
                        "now": NOW,
                    },
                )
                await conn.execute(
                    text("UPDATE taxonomy_version SET status = 'in_validation' WHERE id = :v"),
                    {"v": draft.id},
                )
                await conn.execute(
                    text(
                        "INSERT INTO validation_signature (stage_id, signer_oid, signed_at) "
                        "VALUES (:s, 'old-signer', :now)"
                    ),
                    {"s": stage_id, "now": NOW},
                )
        finally:
            await engine.dispose()

    async def names() -> list[tuple[str, str | None]]:
        engine = create_async_engine(migrated_url)
        try:
            async with PostgresPersistence(engine).reading() as repos:
                version = await repos.versions.get(taxonomy.id, 1)
            assert version is not None and version.validation is not None
            return [(s.signer_oid, s.signer_display_name) for s in version.validation.signatures]
        finally:
            await engine.dispose()

    _downgrade(migrated_url, "0004")
    try:
        asyncio.run(write_old())
    finally:
        _upgrade(migrated_url)
    assert asyncio.run(names()) == [("old-signer", None)]
    _downgrade(migrated_url, "0004")
    _upgrade(migrated_url)
    assert asyncio.run(names()) == [("old-signer", None)]
