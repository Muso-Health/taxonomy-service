"""The seed command (`python -m seed <file>`, the image's seed entrypoint): the committed
seed file, its parsing, and runs against a database."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import seed
from config.container import Container
from taxonomy.application.seed import SeedOutcome, SeedTaxonomy
from taxonomy.domain.errors import SlugAlreadyUsed
from taxonomy.infrastructure.acl.dev_personas import DevTokenVerifier

ROOT = Path(__file__).resolve().parents[1]
SEED_FILE = ROOT / "scripts/deploy/seed/community-feedback-categories.json"


def _raw() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(SEED_FILE.read_text())
    return data


def _write(tmp_path: Path, data: Any) -> Path:
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(data))
    return path


# The committed seed file


def test_the_committed_file_holds_6_groups_and_23_categories() -> None:
    command = seed.load_seed(SEED_FILE)
    assert command.slug == "community-feedback-categories"
    assert command.countries == frozenset({"ML"})
    assert str(command.content_owner_team_id) == "bf28e54f-b2c5-4510-b0a2-dc8628a699ea"
    assert command.required_signatures == 1
    assert [g.code for g in command.groups] == [
        "clinical_health",
        "service_access",
        "gender_household",
        "socioeconomic",
        "safety_justice",
        "other",
    ]
    codes = [c.code for g in command.groups for c in g.categories]
    assert len(codes) == 23 == len(set(codes))
    assert command.groups[-1].categories[0].code == "other"


def test_the_file_is_parsed_faithfully() -> None:
    raw = _raw()
    command = seed.load_seed(SEED_FILE)
    assert (command.name, command.description, command.source) == (
        raw["name"],
        raw["description"],
        raw["source"],
    )
    for group, raw_group in zip(command.groups, raw["groups"], strict=True):
        assert (group.code, group.label_fr, group.description) == (
            raw_group["code"],
            raw_group["label_fr"],
            raw_group["description"],
        )
        for item, raw_item in zip(group.categories, raw_group["categories"], strict=True):
            assert item.code == raw_item["code"]
            assert list(item.provenance_tags) == raw_item["provenance_tags"]
            for key in ("label_fr", "definition", "inclusion", "exclusion", "example"):
                assert getattr(item, key) == raw_item[key]


# Malformed files


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda d: d.pop("slug"), "slug"),
        (lambda d: d["groups"][0]["categories"][1].pop("definition"), "groups[0].categories[1]"),
        (lambda d: d["groups"][2].update(categories="none"), "groups[2].categories"),
        (lambda d: d["groups"][0]["categories"][0].update(provenance_tags=[1]), "provenance_tags"),
        (lambda d: d.update(required_signatures="1"), "required_signatures"),
        (lambda d: d.update(content_owner_team_id="not-a-uuid"), "content_owner_team_id"),
        (lambda d: d["groups"][1].update(colour="red"), "colour"),
    ],
)
def test_a_malformed_file_is_refused_naming_the_place(
    tmp_path: Path, damage: Any, message: str
) -> None:
    data = _raw()
    damage(data)
    with pytest.raises(seed.SeedFileError, match=message.replace("[", r"\[").replace("]", r"\]")):
        seed.load_seed(_write(tmp_path, data))


def test_a_file_that_is_not_json_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "seed.json"
    path.write_text("{")
    with pytest.raises(seed.SeedFileError):
        seed.load_seed(path)


# The command


def test_usage_and_file_errors_exit_2(tmp_path: Path) -> None:
    assert seed.main([]) == 2
    assert seed.main([str(tmp_path / "missing.json")]) == 2
    assert seed.main([str(_write(tmp_path, {"slug": "x"}))]) == 2


@pytest.fixture
def in_memory(monkeypatch: pytest.MonkeyPatch) -> Container:
    container = Container.in_memory(token_verifier=DevTokenVerifier())
    monkeypatch.setattr("seed.Container.for_database", lambda settings: container)
    return container


def test_it_seeds_then_reports_it_present(
    in_memory: Container, capsys: pytest.CaptureFixture[str]
) -> None:
    assert seed.main([str(SEED_FILE)]) == 0
    first = capsys.readouterr().out
    assert (
        "SEED created community-feedback-categories: version 1 validated and active, "
        "6 groups, 23 categories" in first
    )
    assert seed.main([str(SEED_FILE)]) == 0
    assert "SEED already present community-feedback-categories" in capsys.readouterr().out


def test_a_database_failure_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(settings: object) -> Container:
        raise OSError("database unreachable")

    monkeypatch.setattr("seed.Container.for_database", unreachable)
    assert seed.main([str(SEED_FILE)]) == 1


async def test_a_concurrent_seed_of_the_same_slug_is_reported_present() -> None:
    present = SeedOutcome(
        created=False, taxonomy_id=uuid4(), slug="s", version=1, groups=6, categories=23
    )

    class RacingContainer:
        calls = 0

        async def run(self, build: object, command: SeedTaxonomy) -> SeedOutcome:
            self.calls += 1
            if self.calls == 1:
                raise SlugAlreadyUsed("s")
            return present

    racing = RacingContainer()
    assert await seed.run_seed(racing, seed.load_seed(SEED_FILE)) is present
    assert racing.calls == 2


@pytest.mark.integration
def test_the_command_seeds_the_configured_database_once(migrated_url: str) -> None:
    async def reset_and_count(reset: bool) -> tuple[int, int, str | None]:
        engine = create_async_engine(migrated_url)
        try:
            async with engine.begin() as conn:
                if reset:
                    await conn.execute(text("UPDATE taxonomy SET active_version_id = NULL"))
                    for table in ("validation_signature", "validation_stage", "term"):
                        await conn.execute(text(f"DELETE FROM {table}"))
                    await conn.execute(text("DELETE FROM taxonomy_version"))
                    await conn.execute(text("DELETE FROM taxonomy_country"))
                    await conn.execute(text("DELETE FROM taxonomy"))
                versions = await conn.scalar(text("SELECT count(*) FROM taxonomy_version"))
                terms = await conn.scalar(text("SELECT count(*) FROM term"))
                status = await conn.scalar(
                    text(
                        "SELECT v.status FROM taxonomy t JOIN taxonomy_version v "
                        "ON v.id = t.active_version_id WHERE t.slug = :s"
                    ),
                    {"s": "community-feedback-categories"},
                )
                return int(versions or 0), int(terms or 0), status
        finally:
            await engine.dispose()

    asyncio.run(reset_and_count(reset=True))
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("TAXONOMY_")},
        "PYTHONPATH": str(ROOT / "src"),
        "TAXONOMY_DATABASE_URL": migrated_url,
    }

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "seed", str(SEED_FILE)],
            cwd="/",
            env=env,
            capture_output=True,
            text=True,
        )

    done = run()
    assert done.returncode == 0, done.stderr
    assert "SEED created community-feedback-categories" in done.stdout
    assert asyncio.run(reset_and_count(reset=False)) == (1, 29, "validated")
    again = run()
    assert again.returncode == 0, again.stderr
    assert "SEED already present community-feedback-categories" in again.stdout
    assert asyncio.run(reset_and_count(reset=False)) == (1, 29, "validated")
