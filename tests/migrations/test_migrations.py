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
