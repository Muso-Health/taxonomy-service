"""The own instructions import command (`python -m seed_own_instructions <file> ...`): its
arguments and file, and runs in memory and against a database."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import seed_own_instructions as importer
from config.container import Container
from taxonomy.application.seed_own_instructions import ImportOutcome, ImportOwnInstructions
from taxonomy.domain.errors import OwnInstructionsKeyAlreadyUsed
from taxonomy.infrastructure.acl.dev_personas import DevTokenVerifier
from taxonomy.infrastructure.memory.membership import InMemoryMembership

ROOT = Path(__file__).resolve().parents[1]
TEAM = "bf28e54f-b2c5-4510-b0a2-dc8628a699ea"
AUTHOR = "d0000000-0000-4000-8000-000000000001"  # the dev admin persona
BODY = "malaria: palu; paludisme\r\n\n  fever : fièvre ; corps chaud\ncough: toux;\n"


def _file(tmp_path: Path, body: str = BODY) -> Path:
    path = tmp_path / "entities.txt"
    path.write_bytes(body.encode("utf-8"))
    return path


def _args(path: Path, *extra: str) -> list[str]:
    return [
        str(path),
        "--key",
        "entities",
        "--name",
        "Entities",
        "--team",
        TEAM,
        "--author-oid",
        AUTHOR,
        "--author-name",
        "Aminata Diallo",
        "--label",
        "data-catalog-engine",
        *extra,
    ]


# Arguments and file


def test_the_file_is_read_exactly_as_the_body(tmp_path: Path) -> None:
    command = importer.load_import(_args(_file(tmp_path), "--description", "The dictionary"))
    assert command.body == BODY
    assert (command.key, command.name, command.description) == (
        "entities",
        "Entities",
        "The dictionary",
    )
    assert (str(command.content_owner_team_id), command.author_oid) == (TEAM, AUTHOR)
    assert (command.author_display_name, command.label) == ("Aminata Diallo", "data-catalog-engine")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("malaria: palu\nmalaria: paludisme\n", "'malaria' on line 2 is already on line 1"),
        ("malaria: palu\n\nfever\n", "line 3"),
        ("malaria: ;\n", "has no term"),
        ("\n  \n", "required"),
    ],
)
def test_an_invalid_dictionary_is_refused_naming_the_line(
    tmp_path: Path, body: str, message: str
) -> None:
    with pytest.raises(importer.ImportFileError, match=message):
        importer.load_import(_args(_file(tmp_path, body)))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (["--team", "not-a-uuid"], "--team"),
        (["--key", "Not A Slug"], "slug"),
        (["--name", " "], "--name"),
        (["--author-oid", " "], "--author-oid"),
    ],
)
def test_bad_arguments_are_refused(tmp_path: Path, change: list[str], message: str) -> None:
    with pytest.raises(importer.ImportFileError, match=message):
        importer.load_import(_args(_file(tmp_path), *change))


def test_usage_and_file_errors_exit_2(tmp_path: Path) -> None:
    assert importer.main([]) == 2
    assert importer.main([str(_file(tmp_path))]) == 2  # no --key etc.
    assert importer.main(_args(tmp_path / "missing.txt")) == 2
    assert importer.main(_args(_file(tmp_path, "no colon\n"))) == 2
    invalid_utf8 = tmp_path / "latin1.txt"
    invalid_utf8.write_bytes("fièvre: chaud".encode("latin-1"))
    assert importer.main(_args(invalid_utf8)) == 2


# The command


@pytest.fixture
def membership() -> InMemoryMembership:
    membership = InMemoryMembership()
    membership.grant(AUTHOR, UUID(TEAM))
    return membership


@pytest.fixture
def in_memory(monkeypatch: pytest.MonkeyPatch, membership: InMemoryMembership) -> Container:
    container = Container.in_memory(token_verifier=DevTokenVerifier(), membership=membership)
    monkeypatch.setattr("seed_own_instructions.Container.for_import", lambda settings: container)
    return container


def test_it_imports_then_reports_it_present(
    tmp_path: Path, in_memory: Container, capsys: pytest.CaptureFixture[str]
) -> None:
    assert importer.main(_args(_file(tmp_path))) == 0
    first = capsys.readouterr().out
    assert (
        f"SEED created own instructions entities: version 1 validated (signed by {AUTHOR}) "
        "and active, 3 entries" in first
    )
    assert importer.main(_args(_file(tmp_path, "other: x\n"))) == 0
    again = capsys.readouterr().out
    assert "SEED already present own instructions entities" in again
    assert "active version 1): nothing changed" in again


def test_an_author_not_covering_the_team_exits_1_writing_nothing(
    tmp_path: Path, in_memory: Container, membership: InMemoryMembership
) -> None:
    membership.revoke(AUTHOR, UUID(TEAM))
    assert importer.main(_args(_file(tmp_path))) == 1

    async def present() -> bool:
        async with in_memory.persistence.reading() as repos:
            return await repos.own_instructions.get("entities") is not None

    assert asyncio.run(present()) is False


def test_a_database_failure_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(settings: object) -> Container:
        raise OSError("database unreachable")

    monkeypatch.setattr("seed_own_instructions.Container.for_import", unreachable)
    assert importer.main(_args(_file(tmp_path))) == 1


async def test_a_concurrent_import_of_the_same_key_is_reported_present(tmp_path: Path) -> None:
    present = ImportOutcome(
        created=False, key="entities", own_instructions_id=uuid4(), active_version=1
    )

    class RacingContainer:
        calls = 0

        async def call(self, build: object, command: ImportOwnInstructions) -> ImportOutcome:
            self.calls += 1
            if self.calls == 1:
                raise OwnInstructionsKeyAlreadyUsed("entities")
            return present

    racing = RacingContainer()
    command = importer.load_import(_args(_file(tmp_path)))
    assert await importer.run_import(racing, command) is present
    assert racing.calls == 2


@pytest.mark.integration
def test_the_command_imports_into_the_configured_database_once(
    migrated_url: str, tmp_path: Path
) -> None:
    async def reset_and_read(reset: bool) -> tuple[Any, ...]:
        engine = create_async_engine(migrated_url)
        try:
            async with engine.begin() as conn:
                if reset:
                    await conn.execute(text("UPDATE own_instructions SET active_version_id = NULL"))
                    await conn.execute(text("DELETE FROM own_instructions"))
                row = (
                    await conn.execute(
                        text(
                            "SELECT v.version, v.status, v.body, v.label, v.author_oid, "
                            "(SELECT count(*) FROM own_instructions_version) AS versions, "
                            "(SELECT string_agg(s.signer_oid, ',') FROM "
                            "own_instructions_validation_stage st JOIN "
                            "own_instructions_validation_signature s ON s.stage_id = st.id "
                            "WHERE st.own_instructions_version_id = v.id) AS signers "
                            "FROM own_instructions o JOIN own_instructions_version v "
                            "ON v.id = o.active_version_id WHERE o.key = 'entities'"
                        )
                    )
                ).one_or_none()
                return tuple(row) if row is not None else ()
        finally:
            await engine.dispose()

    asyncio.run(reset_and_read(reset=True))
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("TAXONOMY_")},
        "PYTHONPATH": str(ROOT / "src"),
        "TAXONOMY_DATABASE_URL": migrated_url,
        # The dev provider: the admin persona (the author) covers every team.
        "TAXONOMY_MEMBERSHIP_PROVIDER": "dev",
    }
    for marker in ("K_SERVICE", "CLOUD_RUN_JOB"):
        env.pop(marker, None)
    path = _file(tmp_path)

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "seed_own_instructions", *_args(path)],
            cwd="/",
            env=env,
            capture_output=True,
            text=True,
        )

    expected = (1, "validated", BODY, "data-catalog-engine", AUTHOR, 1, AUTHOR)
    done = run()
    assert done.returncode == 0, done.stderr
    assert "SEED created own instructions entities" in done.stdout
    assert asyncio.run(reset_and_read(reset=False)) == expected
    again = run()
    assert again.returncode == 0, again.stderr
    assert "SEED already present own instructions entities" in again.stdout
    assert asyncio.run(reset_and_read(reset=False)) == expected
