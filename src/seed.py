"""The seed entrypoint: enters a taxonomy described by a seed file as an already validated,
active version 1 in the configured database (the Cloud SQL instance or
TAXONOMY_DATABASE_URL, exactly as the migration connects). Idempotent: a taxonomy with the
file's slug already there is left untouched.

    python -m seed /app/seed/community-feedback-categories.json   # a Cloud Run job

The outcome is ONE line starting with "SEED " on stdout (scripts/deploy/seed.sh reads it from
the job's logs). Exit codes: 0 created or already present, 1 the seed failed (nothing is
written), 2 a usage or seed file error.

Seed file: {slug, name, description, countries: [ISO alpha-2], content_owner_team_id,
required_signatures, source?, groups: [{code, label_fr, description, categories: [{code,
label_fr, provenance_tags: [str], definition, inclusion, exclusion, example}]}]}; any other
member is refused.
"""

import asyncio
import json
import logging
import sys
from collections.abc import Sequence, Set
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from config.container import Container, build_seed_taxonomy
from config.settings import Settings
from taxonomy.application.seed import SeedCategory, SeedGroup, SeedOutcome, SeedTaxonomy
from taxonomy.domain.errors import SlugAlreadyUsed

_LOG = logging.getLogger("taxonomy.seed")

_TAXONOMY_KEYS = {
    "slug",
    "name",
    "description",
    "countries",
    "content_owner_team_id",
    "required_signatures",
    "groups",
}
_OPTIONAL_TAXONOMY_KEYS = {"source"}
_GROUP_KEYS = {"code", "label_fr", "description", "categories"}
_CATEGORY_KEYS = {
    "code",
    "label_fr",
    "provenance_tags",
    "definition",
    "inclusion",
    "exclusion",
    "example",
}


class SeedFileError(ValueError):
    """The seed file is unreadable or not of the expected shape (the message says where)."""


def _object(
    value: Any, where: str, required: Set[str], optional: Set[str] = frozenset()
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SeedFileError(f"{where}: an object is expected")
    missing = sorted(required - value.keys())
    if missing:
        raise SeedFileError(f"{where}: missing {', '.join(missing)}")
    unknown = sorted(value.keys() - required - optional)
    if unknown:
        raise SeedFileError(f"{where}: unknown member(s) {', '.join(unknown)}")
    return value


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise SeedFileError(f"{where}: a string is expected")
    return value


def _list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise SeedFileError(f"{where}: a list is expected")
    return value


def _category(value: Any, where: str) -> SeedCategory:
    raw = _object(value, where, _CATEGORY_KEYS)
    tags = _list(raw["provenance_tags"], f"{where}.provenance_tags")
    return SeedCategory(
        code=_text(raw["code"], f"{where}.code"),
        label_fr=_text(raw["label_fr"], f"{where}.label_fr"),
        provenance_tags=tuple(
            _text(tag, f"{where}.provenance_tags[{i}]") for i, tag in enumerate(tags)
        ),
        definition=_text(raw["definition"], f"{where}.definition"),
        inclusion=_text(raw["inclusion"], f"{where}.inclusion"),
        exclusion=_text(raw["exclusion"], f"{where}.exclusion"),
        example=_text(raw["example"], f"{where}.example"),
    )


def _group(value: Any, where: str) -> SeedGroup:
    raw = _object(value, where, _GROUP_KEYS)
    categories = _list(raw["categories"], f"{where}.categories")
    return SeedGroup(
        code=_text(raw["code"], f"{where}.code"),
        label_fr=_text(raw["label_fr"], f"{where}.label_fr"),
        description=_text(raw["description"], f"{where}.description"),
        categories=tuple(
            _category(c, f"{where}.categories[{i}]") for i, c in enumerate(categories)
        ),
    )


def parse_seed(data: Any) -> SeedTaxonomy:
    raw = _object(data, "the seed", _TAXONOMY_KEYS, _OPTIONAL_TAXONOMY_KEYS)
    signatures = raw["required_signatures"]
    if not isinstance(signatures, int) or isinstance(signatures, bool):
        raise SeedFileError("required_signatures: an integer is expected")
    team_text = _text(raw["content_owner_team_id"], "content_owner_team_id")
    try:
        team = UUID(team_text)
    except ValueError:
        raise SeedFileError("content_owner_team_id: a UUID is expected") from None
    source = raw.get("source")
    groups = _list(raw["groups"], "groups")
    return SeedTaxonomy(
        slug=_text(raw["slug"], "slug"),
        name=_text(raw["name"], "name"),
        description=_text(raw["description"], "description"),
        countries=frozenset(
            _text(c, f"countries[{i}]") for i, c in enumerate(_list(raw["countries"], "countries"))
        ),
        content_owner_team_id=team,
        required_signatures=signatures,
        groups=tuple(_group(g, f"groups[{i}]") for i, g in enumerate(groups)),
        source=_text(source, "source") if source is not None else None,
    )


def load_seed(path: Path) -> SeedTaxonomy:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SeedFileError(f"{path}: {error}") from None
    return parse_seed(data)


class _Runner(Protocol):
    async def run(self, build: Any, command: SeedTaxonomy) -> SeedOutcome: ...


async def run_seed(container: _Runner, command: SeedTaxonomy) -> SeedOutcome:
    """One write; when a concurrent seed took the slug first, once more (it then finds it)."""
    try:
        return await container.run(build_seed_taxonomy, command)
    except SlugAlreadyUsed:
        return await container.run(build_seed_taxonomy, command)


async def _seed(command: SeedTaxonomy) -> SeedOutcome:
    container = Container.for_database(Settings())
    try:
        return await run_seed(container, command)
    finally:
        await container.aclose()


def report(outcome: SeedOutcome) -> str:
    if outcome.created:
        return (
            f"SEED created {outcome.slug}: version {outcome.version} validated and active, "
            f"{outcome.groups} groups, {outcome.categories} categories "
            f"(taxonomy {outcome.taxonomy_id})"
        )
    return f"SEED already present {outcome.slug} (taxonomy {outcome.taxonomy_id}): nothing changed"


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        _LOG.error("usage: python -m seed <seed file>")
        return 2
    try:
        command = load_seed(Path(args[0]))
    except SeedFileError as error:
        _LOG.error("seed file refused: %s", error)
        return 2
    try:
        outcome = asyncio.run(_seed(command))
    except Exception as error:
        _LOG.error("seed failed: %s: %s", type(error).__name__, error)
        return 1
    print(report(outcome), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
