"""The migrate command (`python -m migrate`, the image's migration entrypoint)."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import migrate
from tests.conftest import _downgrade

ROOT = Path(__file__).resolve().parents[1]


def test_it_upgrades_to_head_with_the_repository_migrations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, str]] = []
    monkeypatch.setattr("migrate.command.upgrade", lambda cfg, rev: calls.append((cfg, rev)))
    assert migrate.main([]) == 0
    [(cfg, revision)] = calls
    assert revision == "head"
    assert Path(cfg.get_main_option("script_location")) == ROOT / "migrations"
    assert Path(cfg.config_file_name) == ROOT / "alembic.ini"


def test_a_failure_is_a_non_zero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(cfg: Any, rev: str) -> None:
        raise RuntimeError("database unreachable")

    monkeypatch.setattr("migrate.command.upgrade", fail)
    assert migrate.main([]) == 1


async def _version(url: str) -> str | None:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            found = await conn.scalar(text("SELECT version_num FROM alembic_version"))
            return str(found) if found is not None else None
    finally:
        await engine.dispose()


@pytest.mark.integration
def test_the_command_migrates_the_configured_database(migrated_url: str) -> None:
    _downgrade(migrated_url)
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("TAXONOMY_")},
        "PYTHONPATH": str(ROOT / "src"),
        "TAXONOMY_DATABASE_URL": migrated_url,
    }
    done = subprocess.run(
        [sys.executable, "-m", "migrate"], cwd="/", env=env, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    assert asyncio.run(_version(migrated_url)) == "0007"
