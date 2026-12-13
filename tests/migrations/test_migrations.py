import asyncio
from typing import Any
from uuid import UUID, uuid4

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
    from tests.taxonomy.domain.builders import NOW, a_taxonomy, unique_slug

    async def write() -> TaxonomyVersion:
        engine = create_async_engine(migrated_url)
        try:
            taxonomy = a_taxonomy(slug=unique_slug())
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


async def _old_version(url: str, taxonomy: Any, *, status: str = "draft") -> UUID:
    """A version row written as before 0006 (no author name), its taxonomy through the repo."""
    from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
    from tests.taxonomy.domain.builders import NOW

    engine = create_async_engine(url)
    try:
        async with PostgresPersistence(engine).writing() as repos:
            await repos.taxonomies.add(taxonomy)
        version_id = uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO taxonomy_version (id, taxonomy_id, version, status, created_at, "
                    "author_oid) VALUES (:id, :t, 1, :status, :now, 'old-author')"
                ),
                {"id": version_id, "t": taxonomy.id, "status": status, "now": NOW},
            )
        return version_id
    finally:
        await engine.dispose()


async def _loaded(url: str, taxonomy_id: UUID) -> Any:
    from taxonomy.infrastructure.persistence.persistence import PostgresPersistence

    engine = create_async_engine(url)
    try:
        async with PostgresPersistence(engine).reading() as repos:
            version = await repos.versions.get(taxonomy_id, 1)
        assert version is not None
        return version
    finally:
        await engine.dispose()


def _signers(version: Any) -> list[tuple[str, str | None]]:
    return [(s.signer_oid, s.signer_display_name) for s in version.validation.signatures]


def test_signatures_written_before_display_names_read_with_none(migrated_url: str) -> None:
    """0005 over a signature stored without a name, and back: the read does not fail."""
    from tests.taxonomy.domain.builders import NOW, a_taxonomy, unique_slug

    taxonomy = a_taxonomy(slug=unique_slug(), required_signatures=2)

    async def write_old() -> None:
        version_id = await _old_version(migrated_url, taxonomy, status="in_validation")
        engine = create_async_engine(migrated_url)
        try:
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
                        "v": version_id,
                        "team": taxonomy.content_owner_team_id,
                        "now": NOW,
                    },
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

    _downgrade(migrated_url, "0004")
    try:
        asyncio.run(write_old())
    finally:
        _upgrade(migrated_url)
    assert _signers(asyncio.run(_loaded(migrated_url, taxonomy.id))) == [("old-signer", None)]
    _downgrade(migrated_url, "0004")
    _upgrade(migrated_url)
    assert _signers(asyncio.run(_loaded(migrated_url, taxonomy.id))) == [("old-signer", None)]


def test_versions_written_before_author_names_read_and_sign_with_none(
    migrated_url: str,
) -> None:
    """0006 over a draft stored without its author's name: it reads as None and its author's
    automatic signature has no name; down and up again keeps the signature."""
    from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
    from tests.taxonomy.domain.builders import NOW, a_taxonomy, unique_slug

    taxonomy = a_taxonomy(slug=unique_slug(), required_signatures=2)

    async def submit() -> None:
        engine = create_async_engine(migrated_url)
        try:
            async with PostgresPersistence(engine).writing() as repos:
                draft = await repos.versions.get(taxonomy.id, 1)
                assert draft is not None and draft.author_display_name is None
                draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=NOW, author_covers=True)
                await repos.versions.save(draft)
        finally:
            await engine.dispose()

    _downgrade(migrated_url, "0005")
    try:
        asyncio.run(_old_version(migrated_url, taxonomy))
    finally:
        _upgrade(migrated_url)
    assert asyncio.run(_loaded(migrated_url, taxonomy.id)).author_display_name is None
    asyncio.run(submit())
    assert _signers(asyncio.run(_loaded(migrated_url, taxonomy.id))) == [("old-author", None)]
    _downgrade(migrated_url, "0005")
    _upgrade(migrated_url)
    loaded = asyncio.run(_loaded(migrated_url, taxonomy.id))
    assert (loaded.author_display_name, _signers(loaded)) == (None, [("old-author", None)])


def test_author_names_are_dropped_by_the_downgrade_only(migrated_url: str) -> None:
    from taxonomy.domain.model.version import TaxonomyVersion
    from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
    from tests.taxonomy.domain.builders import NOW, a_taxonomy, unique_slug

    taxonomy = a_taxonomy(slug=unique_slug())

    async def write() -> None:
        engine = create_async_engine(migrated_url)
        try:
            draft = TaxonomyVersion.first_draft(
                id=uuid4(),
                taxonomy_id=taxonomy.id,
                now=NOW,
                author_oid="a",
                author_display_name="A",
            )
            async with PostgresPersistence(engine).writing() as repos:
                await repos.taxonomies.add(taxonomy)
                await repos.versions.add(draft)
        finally:
            await engine.dispose()

    asyncio.run(write())
    assert asyncio.run(_loaded(migrated_url, taxonomy.id)).author_display_name == "A"
    _downgrade(migrated_url, "0005")
    _upgrade(migrated_url)
    loaded = asyncio.run(_loaded(migrated_url, taxonomy.id))
    assert (loaded.author_oid, loaded.author_display_name) == ("a", None)
