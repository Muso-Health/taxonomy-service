"""Importing own instructions: created through the normal submit and auto-sign, active, in
one write after membership is asked; idempotent on the key; nothing written on a refusal."""

from typing import Any

import pytest

from taxonomy.application.errors import OwnInstructionsNotAuthorized
from taxonomy.application.seed_own_instructions import (
    ImportOwnInstructions,
    ImportOwnInstructionsHandler,
)
from taxonomy.domain.errors import InvalidOwnInstructionsBody, InvalidValue
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from tests.taxonomy.application.test_own_instructions import CheckedMembership, FixedClock, Store
from tests.taxonomy.domain.builders import NOW, TEAM

AUTHOR = "author-oid"
BODY = "malaria: palu; paludisme\n\nfever: fièvre\n"


def command(**overrides: Any) -> ImportOwnInstructions:
    given: dict[str, Any] = {
        "key": "entities",
        "name": "Entities",
        "description": "The dictionary",
        "content_owner_team_id": TEAM,
        "body": BODY,
        "author_oid": AUTHOR,
        "author_display_name": "Author",
        "label": "data-catalog-engine",
    }
    return ImportOwnInstructions(**{**given, **overrides})


@pytest.fixture
def store() -> Store:
    return Store()


@pytest.fixture
def membership(store: Store) -> CheckedMembership:
    membership = CheckedMembership(store)
    membership.grant(AUTHOR, TEAM)
    return membership


@pytest.fixture
def handler(store: Store, membership: InMemoryMembership) -> ImportOwnInstructionsHandler:
    return ImportOwnInstructionsHandler(store, membership, FixedClock())


async def test_it_imports_a_signed_validated_active_version_1(
    handler: ImportOwnInstructionsHandler, store: Store, membership: CheckedMembership
) -> None:
    outcome = await handler(command())
    assert (outcome.created, outcome.key, outcome.active_version) == (True, "entities", 1)
    assert store.writes == 1
    assert membership.asked == [(AUTHOR, frozenset())]
    async with store.reading() as repos:
        aggregate = await repos.own_instructions.get("entities")
        assert aggregate is not None and aggregate.id == outcome.own_instructions_id
        version = await repos.own_instructions_versions.get(aggregate.id, 1)
    assert version is not None and aggregate.active_version_id == version.id
    assert (version.status, version.body, version.label) == (
        VersionStatus.VALIDATED,
        BODY,
        "data-catalog-engine",
    )
    assert (version.author_oid, version.validated_at) == (AUTHOR, NOW)
    assert version.validation is not None  # signed, not seeded
    assert version.validation.team_id == TEAM
    assert [(s.signer_oid, s.signer_display_name) for s in version.validation.signatures] == [
        (AUTHOR, "Author")
    ]


async def test_a_second_import_of_the_key_changes_nothing(
    handler: ImportOwnInstructionsHandler, store: Store, membership: CheckedMembership
) -> None:
    first = await handler(command())
    again = await handler(command(body="other: x", name="Other"))
    assert (again.created, again.own_instructions_id, again.active_version) == (
        False,
        first.own_instructions_id,
        1,
    )
    assert store.writes == 1 and len(membership.asked) == 1
    async with store.reading() as repos:
        aggregate = await repos.own_instructions.get("entities")
        assert aggregate is not None and aggregate.name == "Entities"
        assert len(await repos.own_instructions_versions.summaries(aggregate.id)) == 1


async def test_present_without_an_active_version_reports_none(
    handler: ImportOwnInstructionsHandler, store: Store
) -> None:
    await handler(command())
    async with store.writing() as repos:
        aggregate = await repos.own_instructions.get("entities")
        assert aggregate is not None
        aggregate.set_active(None, now=NOW)
        await repos.own_instructions.save(aggregate)
    assert (await handler(command())).active_version is None


async def test_an_author_not_covering_the_team_imports_nothing(
    handler: ImportOwnInstructionsHandler, store: Store, membership: CheckedMembership
) -> None:
    membership.revoke(AUTHOR, TEAM)
    with pytest.raises(OwnInstructionsNotAuthorized):
        await handler(command())
    assert store.writes == 0


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"body": "malaria: palu\nmalaria: paludisme"}, InvalidOwnInstructionsBody),
        ({"body": "no colon"}, InvalidOwnInstructionsBody),
        ({"body": "  \n"}, InvalidOwnInstructionsBody),
        ({"key": "Not A Slug"}, InvalidValue),
        ({"author_oid": " "}, InvalidValue),
    ],
)
async def test_invalid_input_is_refused_before_membership_is_asked(
    handler: ImportOwnInstructionsHandler,
    store: Store,
    membership: CheckedMembership,
    changes: dict[str, Any],
    error: type[Exception],
) -> None:
    with pytest.raises(error):
        await handler(command(**changes))
    assert membership.asked == [] and store.writes == 0


async def test_an_imported_resource_needs_one_signature_its_author_s() -> None:
    store = InMemoryPersistence()
    membership = InMemoryMembership()
    membership.grant(AUTHOR, TEAM)
    outcome = await ImportOwnInstructionsHandler(store, membership, FixedClock())(command())
    async with store.reading() as repos:
        aggregate = await repos.own_instructions.get("entities")
    assert aggregate is not None and aggregate.id == outcome.own_instructions_id
    assert aggregate.required_signatures == 1
