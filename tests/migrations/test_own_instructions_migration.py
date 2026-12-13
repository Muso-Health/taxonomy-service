"""Migration 0008: what the own instructions tables guarantee by themselves (raw SQL), up
and down."""

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.conftest import _downgrade, _upgrade
from tests.taxonomy.domain.builders import LATER, NOW, TEAM

pytestmark = pytest.mark.integration

TABLES = {
    "own_instructions",
    "own_instructions_version",
    "own_instructions_validation_stage",
    "own_instructions_validation_signature",
}
# Created by later revisions, so dropped too when going down to 0007.
LATER_TABLES = {
    "analysis_profile",
    "analysis_profile_version",
    "analysis_profile_validation_stage",
    "analysis_profile_validation_signature",
}


async def _insert(engine: AsyncEngine, table: str, row: dict[str, Any]) -> Any:
    columns = ", ".join(row)
    values = ", ".join(f":{c}" for c in row)
    async with engine.begin() as conn:
        await conn.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({values})"), row)
    return row.get("id")


async def _own_instructions(engine: AsyncEngine, **overrides: Any) -> Any:
    row = {
        "id": uuid4(),
        "key": f"k-{uuid4().hex}",
        "name": "P",
        "content_owner_team_id": TEAM,
        "created_at": NOW,
        "updated_at": NOW,
    }
    return await _insert(engine, "own_instructions", {**row, **overrides})


async def _version(engine: AsyncEngine, own_instructions_id: Any, **overrides: Any) -> Any:
    row = {
        "id": uuid4(),
        "own_instructions_id": own_instructions_id,
        "version": 1,
        "status": "draft",
        "body": "malaria: palu",
        "created_at": NOW,
    }
    return await _insert(engine, "own_instructions_version", {**row, **overrides})


async def _stage(engine: AsyncEngine, version_id: Any, **overrides: Any) -> Any:
    row = {
        "id": uuid4(),
        "own_instructions_version_id": version_id,
        "role": "content_owner",
        "team_id": TEAM,
        "required_signatures": 1,
        "opened_at": NOW,
    }
    return await _insert(engine, "own_instructions_validation_stage", {**row, **overrides})


async def test_own_instructions_require_a_signature(db_engine: AsyncEngine) -> None:
    with pytest.raises(IntegrityError, match='"ck_own_instructions_required_signatures_positive"'):
        await _own_instructions(db_engine, required_signatures=0)


async def test_the_default_is_one_signature_and_keys_are_unique(db_engine: AsyncEngine) -> None:
    await _own_instructions(db_engine, key="entities")
    async with db_engine.connect() as conn:
        assert await conn.scalar(text("SELECT required_signatures FROM own_instructions")) == 1
    with pytest.raises(IntegrityError, match='"uq_own_instructions_key"'):
        await _own_instructions(db_engine, key="entities")


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"version": 0}, "ck_own_instructions_version_version_positive"),
        ({"status": "other"}, "ck_own_instructions_version_status_known"),
        ({"status": "validated"}, "ck_own_instructions_version_validated_at_iff_validated"),
        ({"validated_at": LATER}, "ck_own_instructions_version_validated_at_iff_validated"),
        ({"deprecated_at": LATER}, "ck_own_instructions_version_deprecated_only_validated"),
    ],
)
async def test_a_version_status_is_consistent(
    db_engine: AsyncEngine, overrides: dict[str, Any], constraint: str
) -> None:
    parent = await _own_instructions(db_engine)
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        await _version(db_engine, parent, **overrides)


async def test_numbers_are_unique_and_one_version_is_open(db_engine: AsyncEngine) -> None:
    parent = await _own_instructions(db_engine)
    await _version(db_engine, parent, status="validated", validated_at=NOW)
    with pytest.raises(
        IntegrityError, match='"uq_own_instructions_version_own_instructions_id_version"'
    ):
        await _version(db_engine, parent)
    await _version(db_engine, parent, version=2, status="in_validation")
    with pytest.raises(IntegrityError, match='"uq_own_instructions_version_one_open"'):
        await _version(db_engine, parent, version=3)


async def test_the_active_version_belongs_to_the_resource(db_engine: AsyncEngine) -> None:
    first, second = await _own_instructions(db_engine), await _own_instructions(db_engine)
    version = await _version(db_engine, first)
    statement = text("UPDATE own_instructions SET active_version_id = :v WHERE id = :p")
    async with db_engine.begin() as conn:
        await conn.execute(statement, {"v": version, "p": first})
    with pytest.raises(IntegrityError, match='"fk_own_instructions_active_version"'):
        async with db_engine.begin() as conn:
            await conn.execute(statement, {"v": version, "p": second})


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"role": "other"}, "ck_own_instructions_validation_stage_role_known"),
        ({"required_signatures": 0}, "ck_own_instructions_validation_stage_signatures_positive"),
    ],
)
async def test_a_stage_is_consistent(
    db_engine: AsyncEngine, overrides: dict[str, Any], constraint: str
) -> None:
    version = await _version(db_engine, await _own_instructions(db_engine))
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        await _stage(db_engine, version, **overrides)


async def test_one_stage_per_version_and_one_signature_per_user(db_engine: AsyncEngine) -> None:
    version = await _version(db_engine, await _own_instructions(db_engine), status="in_validation")
    stage = await _stage(db_engine, version)
    with pytest.raises(IntegrityError, match='"uq_own_instructions_validation_stage_version_id"'):
        await _stage(db_engine, version)
    signature = {"stage_id": stage, "signer_oid": "s", "signed_at": NOW}
    await _insert(db_engine, "own_instructions_validation_signature", signature)
    with pytest.raises(IntegrityError, match='"pk_own_instructions_validation_signature"'):
        await _insert(db_engine, "own_instructions_validation_signature", signature)


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            rows = await conn.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            return set(rows)
    finally:
        await engine.dispose()


async def _write_active_own_instructions(url: str) -> None:
    engine = create_async_engine(url)
    try:
        parent = await _own_instructions(engine)
        version = await _version(engine, parent)
        await _stage(engine, version)
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE own_instructions SET active_version_id = :v"), {"v": version}
            )
    finally:
        await engine.dispose()


async def _clear(url: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE own_instructions SET active_version_id = NULL"))
            await conn.execute(text("DELETE FROM own_instructions"))
    finally:
        await engine.dispose()


def test_the_downgrade_drops_the_own_instructions_tables_only(migrated_url: str) -> None:
    asyncio.run(_clear(migrated_url))
    asyncio.run(_write_active_own_instructions(migrated_url))
    before = asyncio.run(_tables(migrated_url))
    assert before >= TABLES
    _downgrade(migrated_url, "0007")
    try:
        assert asyncio.run(_tables(migrated_url)) == before - TABLES - LATER_TABLES
    finally:
        _upgrade(migrated_url)
    assert asyncio.run(_tables(migrated_url)) == before
