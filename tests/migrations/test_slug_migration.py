"""Migration 0009: every taxonomy gets a slug (backfilled from its name), then the column is
NOT NULL. A name that yields no valid slug, or a backfilled slug already taken, fails the
upgrade loudly and changes nothing."""

import asyncio
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conftest import _downgrade, _upgrade
from tests.taxonomy.domain.builders import NOW, TEAM

pytestmark = pytest.mark.integration


async def _run(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_run(url, sql, params))


def insert(url: str, name: str, slug: str | None = None) -> Any:
    taxonomy_id = uuid4()
    run(
        url,
        "INSERT INTO taxonomy (id, slug, name, content_owner_team_id, created_at, updated_at) "
        "VALUES (:id, :slug, :name, :team, :now, :now)",
        {"id": taxonomy_id, "slug": slug, "name": name, "team": TEAM, "now": NOW},
    )
    return taxonomy_id


def slugs(url: str) -> dict[str, str | None]:
    return {name: slug for name, slug in run(url, "SELECT name, slug FROM taxonomy")}


def revision(url: str) -> str:
    return str(run(url, "SELECT version_num FROM alembic_version")[0][0])


@pytest.fixture
def at_0008(migrated_url: str) -> Iterator[str]:
    """The database emptied and taken down to 0008; emptied and back at head afterwards."""

    def clear() -> None:
        run(migrated_url, "UPDATE taxonomy SET active_version_id = NULL")
        run(migrated_url, "DELETE FROM taxonomy")

    clear()
    _downgrade(migrated_url, "0008")
    try:
        yield migrated_url
    finally:
        clear()
        _upgrade(migrated_url)


def test_missing_slugs_are_backfilled_from_the_name_then_required(at_0008: str) -> None:
    insert(at_0008, "Community Feedback  Categories")
    insert(at_0008, "icd 10")
    insert(at_0008, "Kept", slug="kept-slug")
    _upgrade(at_0008, "0009")
    assert slugs(at_0008) == {
        "Community Feedback  Categories": "community-feedback-categories",
        "icd 10": "icd-10",
        "Kept": "kept-slug",
    }
    with pytest.raises(IntegrityError, match="slug"):
        insert(at_0008, "No slug")


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([("ICD", None), ("Other", "icd")], "already"),
        ([("Same Name", None), ("same name", None)], "already"),
        ([("Symptômes", None)], "not a slug"),
        ([("A/B", None)], "not a slug"),
    ],
)
def test_an_impossible_backfill_fails_and_changes_nothing(
    at_0008: str, rows: list[tuple[str, str | None]], message: str
) -> None:
    for name, slug in rows:
        insert(at_0008, name, slug=slug)
    before = slugs(at_0008)
    with pytest.raises(Exception, match=message):
        _upgrade(at_0008, "0009")
    assert slugs(at_0008) == before
    assert revision(at_0008) == "0008"
    run(at_0008, "DELETE FROM taxonomy")


def test_the_downgrade_keeps_the_slugs_and_allows_none_again(at_0008: str) -> None:
    insert(at_0008, "Named")
    _upgrade(at_0008, "0009")
    _downgrade(at_0008, "0008")
    assert slugs(at_0008) == {"Named": "named"}
    insert(at_0008, "No slug")
    assert slugs(at_0008)["No slug"] is None
