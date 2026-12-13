"""One contract, two adapters, for own instructions: the in-memory store and PostgreSQL
behave the same."""

from uuid import uuid4

import pytest

from taxonomy.application.ports.persistence import Persistence
from taxonomy.domain.errors import (
    DuplicateVersion,
    OwnInstructionsKeyAlreadyUsed,
    VersionAlreadyOpen,
)
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.taxonomy.domain.builders import LATER, NOW
from tests.taxonomy.domain.own_instructions_builders import (
    BODY,
    an_own_instructions_version,
    own_instructions,
)


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def persistence(request: pytest.FixtureRequest) -> Persistence:
    if request.param == "memory":
        return InMemoryPersistence()
    return PostgresPersistence(request.getfixturevalue("db_engine"))


class Boom(Exception):
    pass


async def _stored(persistence: Persistence, **overrides: int) -> OwnInstructions:
    parent = own_instructions(**overrides)  # type: ignore[arg-type]
    async with persistence.writing() as repos:
        await repos.own_instructions.add(parent)
    return parent


async def test_own_instructions_round_trips_by_key(persistence: Persistence) -> None:
    parent = await _stored(persistence, required_signatures=2)
    async with persistence.reading() as repos:
        found = await repos.own_instructions.get("entities")
        assert await repos.own_instructions.get("other") is None
    assert found is not None
    for field in OwnInstructions.__slots__:
        assert getattr(found, field) == getattr(parent, field), field


async def test_own_instructions_key_is_unique(persistence: Persistence) -> None:
    await _stored(persistence)
    with pytest.raises(OwnInstructionsKeyAlreadyUsed):
        await _stored(persistence)


async def test_own_instructions_version_round_trips_with_its_exact_body(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence)
    body = "  É : x ;  y\r\n\n\tz: w \n"
    draft = an_own_instructions_version(parent.id, body=body)
    async with persistence.writing() as repos:
        await repos.own_instructions_versions.add(draft)
    async with persistence.reading() as repos:
        found = await repos.own_instructions_versions.get(parent.id, 1)
        by_id = await repos.own_instructions_versions.get_by_id(draft.id)
        assert await repos.own_instructions_versions.get(parent.id, 2) is None
        assert await repos.own_instructions_versions.get_by_id(uuid4()) is None
        assert await repos.own_instructions_versions.summaries(parent.id) == [draft.summary()]
    assert found is not None and by_id is not None
    assert found.summary() == by_id.summary() == draft.summary()
    assert found.body == body


async def test_own_instructions_body_changes_only_when_saved(persistence: Persistence) -> None:
    parent = await _stored(persistence)
    async with persistence.writing() as repos:
        await repos.own_instructions_versions.add(an_own_instructions_version(parent.id))
    for saved in (False, True):
        async with persistence.writing() as repos:
            draft = await repos.own_instructions_versions.get(parent.id, 1)
            assert draft is not None
            draft.edit_body("new: label")
            if saved:
                await repos.own_instructions_versions.save(draft)
        async with persistence.reading() as repos:
            found = await repos.own_instructions_versions.get(parent.id, 1)
        assert found is not None and found.body == ("new: label" if saved else BODY)


async def test_own_instructions_validation_and_its_signatures_round_trip(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence, required_signatures=2)
    draft = an_own_instructions_version(parent.id)
    async with persistence.writing() as repos:
        await repos.own_instructions_versions.add(draft)
    async with persistence.writing() as repos:
        loaded = await repos.own_instructions_versions.get(parent.id, 1)
        assert loaded is not None
        loaded.submit(stage_id=uuid4(), own_instructions=parent, now=NOW, author_covers=True)
        await repos.own_instructions_versions.save(loaded)
    async with persistence.writing() as repos:
        second = await repos.own_instructions_versions.get(parent.id, 1)
        assert second is not None and second.validation == loaded.validation
        assert second.status is VersionStatus.IN_VALIDATION
        second.sign(signer_oid="s", now=LATER, covers=True, signer_display_name="S")
        await repos.own_instructions_versions.save(second)
    async with persistence.reading() as repos:
        final = await repos.own_instructions_versions.get(parent.id, 1)
    assert final is not None and final.validation == second.validation
    assert (final.status, final.validated_at) == (VersionStatus.VALIDATED, LATER)
    assert final.validation is not None and len(final.validation.signatures) == 2


async def test_the_own_instructions_pointer_and_deprecation_are_saved(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence)
    first = an_own_instructions_version(parent.id, status=VersionStatus.VALIDATED)
    second = an_own_instructions_version(parent.id, version=2, status=VersionStatus.VALIDATED)
    async with persistence.writing() as repos:
        await repos.own_instructions_versions.add(second)
        await repos.own_instructions_versions.add(first)
        parent.set_active(second, now=LATER)
        await repos.own_instructions.save(parent)
        first.deprecate(now=LATER, active_version_id=second.id)
        await repos.own_instructions_versions.save(first)
    async with persistence.reading() as repos:
        found = await repos.own_instructions.get("entities")
        summaries = await repos.own_instructions_versions.summaries(parent.id)
    assert found is not None
    assert (found.active_version_id, found.updated_at) == (second.id, LATER)
    assert [(s.version, s.deprecated_at) for s in summaries] == [(1, LATER), (2, None)]


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
async def test_the_store_refuses_a_second_open_own_instructions_version(
    persistence: Persistence, status: VersionStatus
) -> None:
    parent = await _stored(persistence)
    async with persistence.writing() as repos:
        await repos.own_instructions_versions.add(
            an_own_instructions_version(parent.id, status=status)
        )
    with pytest.raises(VersionAlreadyOpen):
        async with persistence.writing() as repos:
            await repos.own_instructions_versions.add(
                an_own_instructions_version(parent.id, version=2)
            )


async def test_the_store_refuses_a_duplicate_own_instructions_version_number(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence)
    async with persistence.writing() as repos:
        await repos.own_instructions_versions.add(
            an_own_instructions_version(parent.id, status=VersionStatus.VALIDATED)
        )
    with pytest.raises(DuplicateVersion):
        async with persistence.writing() as repos:
            await repos.own_instructions_versions.add(an_own_instructions_version(parent.id))


async def test_a_failed_own_instructions_write_leaves_nothing_behind(
    persistence: Persistence,
) -> None:
    parent = own_instructions()
    with pytest.raises(Boom):
        async with persistence.writing() as repos:
            await repos.own_instructions.add(parent)
            await repos.own_instructions_versions.add(an_own_instructions_version(parent.id))
            raise Boom
    async with persistence.reading() as repos:
        assert await repos.own_instructions.get("entities") is None
        assert await repos.own_instructions_versions.summaries(parent.id) == []
