"""The own instructions import: enters an entity dictionary file as version 1 of the own
instructions with a given key, in the configured database (as the migration connects), with
the configured membership provider. Unlike the taxonomy seed it does NOT bypass signing: the
author must cover the content owner team, signs at submit, which validates the version, and
the version is made active, all in one write. Idempotent: own instructions with the key
already there are left untouched.

    python -m seed_own_instructions /app/seed/entities.txt --key entities \\
        --name "Entities" --team <content owner team UUID> --author-oid <Entra oid> \\
        [--author-name "Name"] [--description "..."] [--label "source"]

The file is the body, decoded as UTF-8 and kept exactly (line endings included): one
`label: term; term` per line, blank lines skipped, every label unique, at least one term per
line.

The outcome is ONE line starting with "SEED " on stdout. Exit codes: 0 created or already
present, 1 the import failed (nothing is written: an author not covering the team, the
database or membership unreachable), 2 a usage or file error.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from config.container import Container, build_import_own_instructions
from config.settings import Settings
from taxonomy.application.seed_own_instructions import ImportOutcome, ImportOwnInstructions
from taxonomy.domain.errors import InvalidValue, OwnInstructionsKeyAlreadyUsed
from taxonomy.domain.model.own_instructions_version import own_instructions_body
from taxonomy.domain.model.values import required_text, slug

_LOG = logging.getLogger("taxonomy.seed_own_instructions")


class ImportFileError(ValueError):
    """The arguments or the file are unusable (the message says which)."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:  # never exits: the caller returns 2
        raise ImportFileError(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="python -m seed_own_instructions", add_help=False)
    parser.add_argument("file", type=Path)
    parser.add_argument("--key", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--team", required=True)
    parser.add_argument("--author-oid", required=True)
    parser.add_argument("--author-name")
    parser.add_argument("--description", default="")
    parser.add_argument("--label")
    return parser


def load_import(argv: Sequence[str]) -> ImportOwnInstructions:
    """The command, every input checked before anything is connected."""
    args = _parser().parse_args(list(argv))
    try:
        team = UUID(args.team)
    except ValueError:
        raise ImportFileError("--team: a UUID is expected") from None
    try:
        body = args.file.read_bytes().decode("utf-8")  # exactly: no newline translation
    except (OSError, ValueError) as error:
        raise ImportFileError(f"{args.file}: {error}") from None
    try:
        slug(args.key)
        required_text(args.name, "--name")
        required_text(args.author_oid, "--author-oid")
        own_instructions_body(body)
    except InvalidValue as error:
        raise ImportFileError(f"{args.file}: {error}") from None
    return ImportOwnInstructions(
        key=args.key,
        name=args.name,
        description=args.description,
        content_owner_team_id=team,
        body=body,
        author_oid=args.author_oid,
        author_display_name=args.author_name,
        label=args.label,
    )


class _Caller(Protocol):
    async def call(self, build: Any, command: ImportOwnInstructions) -> ImportOutcome: ...


async def run_import(container: _Caller, command: ImportOwnInstructions) -> ImportOutcome:
    """When a concurrent import took the key first, once more (it then finds it)."""
    try:
        return await container.call(build_import_own_instructions, command)
    except OwnInstructionsKeyAlreadyUsed:
        return await container.call(build_import_own_instructions, command)


async def _import(command: ImportOwnInstructions) -> ImportOutcome:
    container = Container.for_import(Settings())
    try:
        return await run_import(container, command)
    finally:
        await container.aclose()


def report(outcome: ImportOutcome, command: ImportOwnInstructions) -> str:
    if outcome.created:
        entries = sum(1 for line in command.body.splitlines() if line.strip())
        return (
            f"SEED created own instructions {outcome.key}: version {outcome.active_version} "
            f"validated (signed by {command.author_oid}) and active, {entries} entries "
            f"(own instructions {outcome.own_instructions_id})"
        )
    return (
        f"SEED already present own instructions {outcome.key} "
        f"(own instructions {outcome.own_instructions_id}, active version "
        f"{outcome.active_version}): nothing changed"
    )


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    try:
        command = load_import(sys.argv[1:] if argv is None else argv)
    except ImportFileError as error:
        _LOG.error("import refused: %s", error)
        _LOG.error(
            "usage: python -m seed_own_instructions <file> --key K --name N --team UUID "
            "--author-oid OID [--author-name NAME] [--description D] [--label L]"
        )
        return 2
    try:
        outcome = asyncio.run(_import(command))
    except Exception as error:
        _LOG.error("import failed: %s: %s", type(error).__name__, error)
        return 1
    print(report(outcome, command), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
