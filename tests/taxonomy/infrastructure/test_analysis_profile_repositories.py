"""One contract, two adapters, for analysis profiles: the in-memory store and PostgreSQL
behave the same."""

from dataclasses import replace
from uuid import uuid4

import pytest

from taxonomy.application.ports.persistence import Persistence
from taxonomy.domain.errors import (
    AnalysisProfileKeyAlreadyUsed,
    DuplicateVersion,
    VersionAlreadyOpen,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import ProfileReferences
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.taxonomy.domain.analysis_profile_builders import (
    DIGEST,
    REFERENCES,
    an_analysis_profile_version,
    analysis_profile,
)
from tests.taxonomy.domain.builders import LATER, NOW


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def persistence(request: pytest.FixtureRequest) -> Persistence:
    if request.param == "memory":
        return InMemoryPersistence()
    return PostgresPersistence(request.getfixturevalue("db_engine"))


class Boom(Exception):
    pass


async def _stored(persistence: Persistence, **overrides: int) -> AnalysisProfile:
    parent = analysis_profile(**overrides)  # type: ignore[arg-type]
    async with persistence.writing() as repos:
        await repos.analysis_profiles.add(parent)
    return parent


async def test_analysis_profile_round_trips_by_key(persistence: Persistence) -> None:
    parent = await _stored(persistence, required_signatures=2)
    async with persistence.reading() as repos:
        found = await repos.analysis_profiles.get("default")
        assert await repos.analysis_profiles.get("other") is None
    assert found is not None
    for field in AnalysisProfile.__slots__:
        assert getattr(found, field) == getattr(parent, field), field


async def test_analysis_profile_key_is_unique(persistence: Persistence) -> None:
    await _stored(persistence)
    with pytest.raises(AnalysisProfileKeyAlreadyUsed):
        await _stored(persistence)


@pytest.mark.parametrize("references", [REFERENCES, None])
async def test_analysis_profile_version_round_trips_with_its_references(
    persistence: Persistence, references: ProfileReferences | None
) -> None:
    parent = await _stored(persistence)
    draft = an_analysis_profile_version(parent.id, references=references)
    async with persistence.writing() as repos:
        await repos.analysis_profile_versions.add(draft)
    async with persistence.reading() as repos:
        found = await repos.analysis_profile_versions.get(parent.id, 1)
        by_id = await repos.analysis_profile_versions.get_by_id(draft.id)
        assert await repos.analysis_profile_versions.get(parent.id, 2) is None
        assert await repos.analysis_profile_versions.get_by_id(uuid4()) is None
        assert await repos.analysis_profile_versions.summaries(parent.id) == [draft.summary()]
    assert found is not None and by_id is not None
    assert found.summary() == by_id.summary() == draft.summary()
    assert (found.references, found.digest) == (references, None)


async def test_a_validated_version_round_trips_with_its_digest(persistence: Persistence) -> None:
    parent = await _stored(persistence)
    validated = an_analysis_profile_version(parent.id, status=VersionStatus.VALIDATED)
    async with persistence.writing() as repos:
        await repos.analysis_profile_versions.add(validated)
    async with persistence.reading() as repos:
        found = await repos.analysis_profile_versions.get(parent.id, 1)
    assert found is not None and found.summary() == validated.summary()
    assert (found.digest, found.references) == (DIGEST, REFERENCES)


async def test_analysis_profile_references_change_only_when_saved(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence)
    other = replace(REFERENCES, prompt_key="other", own_instructions_version=7)
    async with persistence.writing() as repos:
        await repos.analysis_profile_versions.add(an_analysis_profile_version(parent.id))
    for saved in (False, True):
        async with persistence.writing() as repos:
            draft = await repos.analysis_profile_versions.get(parent.id, 1)
            assert draft is not None
            draft.set_references(other)
            if saved:
                await repos.analysis_profile_versions.save(draft)
        async with persistence.reading() as repos:
            found = await repos.analysis_profile_versions.get(parent.id, 1)
        assert found is not None and found.references == (other if saved else REFERENCES)


async def test_analysis_profile_validation_and_its_signatures_round_trip(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence, required_signatures=2)
    draft = an_analysis_profile_version(parent.id)
    async with persistence.writing() as repos:
        await repos.analysis_profile_versions.add(draft)
    async with persistence.writing() as repos:
        loaded = await repos.analysis_profile_versions.get(parent.id, 1)
        assert loaded is not None
        loaded.submit(
            stage_id=uuid4(), analysis_profile=parent, now=NOW, author_covers=True, digest=DIGEST
        )
        await repos.analysis_profile_versions.save(loaded)
    async with persistence.writing() as repos:
        second = await repos.analysis_profile_versions.get(parent.id, 1)
        assert second is not None and second.validation == loaded.validation
        assert second.status is VersionStatus.IN_VALIDATION
        assert second.digest is None
        second.sign(signer_oid="s", now=LATER, covers=True, digest=DIGEST, signer_display_name="S")
        await repos.analysis_profile_versions.save(second)
    async with persistence.reading() as repos:
        final = await repos.analysis_profile_versions.get(parent.id, 1)
    assert final is not None and final.validation == second.validation
    assert (final.status, final.validated_at, final.digest) == (
        VersionStatus.VALIDATED,
        LATER,
        DIGEST,
    )
    assert final.validation is not None and len(final.validation.signatures) == 2


async def test_the_analysis_profile_pointer_and_deprecation_are_saved(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence)
    first = an_analysis_profile_version(parent.id, status=VersionStatus.VALIDATED)
    second = an_analysis_profile_version(parent.id, version=2, status=VersionStatus.VALIDATED)
    async with persistence.writing() as repos:
        await repos.analysis_profile_versions.add(second)
        await repos.analysis_profile_versions.add(first)
        parent.set_active(second, now=LATER)
        await repos.analysis_profiles.save(parent)
        first.deprecate(now=LATER, active_version_id=second.id)
        await repos.analysis_profile_versions.save(first)
    async with persistence.reading() as repos:
        found = await repos.analysis_profiles.get("default")
        summaries = await repos.analysis_profile_versions.summaries(parent.id)
    assert found is not None
    assert (found.active_version_id, found.updated_at) == (second.id, LATER)
    assert [(s.version, s.deprecated_at) for s in summaries] == [(1, LATER), (2, None)]


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
async def test_the_store_refuses_a_second_open_analysis_profile_version(
    persistence: Persistence, status: VersionStatus
) -> None:
    parent = await _stored(persistence)
    async with persistence.writing() as repos:
        await repos.analysis_profile_versions.add(
            an_analysis_profile_version(parent.id, status=status)
        )
    with pytest.raises(VersionAlreadyOpen):
        async with persistence.writing() as repos:
            await repos.analysis_profile_versions.add(
                an_analysis_profile_version(parent.id, version=2)
            )


async def test_the_store_refuses_a_duplicate_analysis_profile_version_number(
    persistence: Persistence,
) -> None:
    parent = await _stored(persistence)
    async with persistence.writing() as repos:
        await repos.analysis_profile_versions.add(
            an_analysis_profile_version(parent.id, status=VersionStatus.VALIDATED)
        )
    with pytest.raises(DuplicateVersion):
        async with persistence.writing() as repos:
            await repos.analysis_profile_versions.add(an_analysis_profile_version(parent.id))


async def test_a_failed_analysis_profile_write_leaves_nothing_behind(
    persistence: Persistence,
) -> None:
    parent = analysis_profile()
    with pytest.raises(Boom):
        async with persistence.writing() as repos:
            await repos.analysis_profiles.add(parent)
            await repos.analysis_profile_versions.add(an_analysis_profile_version(parent.id))
            raise Boom
    async with persistence.reading() as repos:
        assert await repos.analysis_profiles.get("default") is None
        assert await repos.analysis_profile_versions.summaries(parent.id) == []
