"""Membership (an HTTP call in production) is resolved from a READ, before the write
transaction opens, so no row lock is held while the catalog answers. The write re-checks
the state it relied on."""

from collections.abc import AsyncIterator, Awaitable, Callable, Set
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest

from taxonomy.application.active import (
    DeprecateVersion,
    DeprecateVersionHandler,
    SetActiveVersion,
    SetActiveVersionHandler,
)
from taxonomy.application.authorization import AsContentOwner
from taxonomy.application.errors import ConcurrentChange, NotAuthorized
from taxonomy.application.ports.persistence import Repositories
from taxonomy.application.taxonomies import (
    OpenDraft,
    OpenDraftHandler,
    UpdateTaxonomy,
    UpdateTaxonomyHandler,
)
from taxonomy.application.terms import AddTerm, AddTermHandler
from taxonomy.application.validation import (
    SignVersion,
    SignVersionHandler,
    SubmitVersion,
    SubmitVersionHandler,
)
from taxonomy.domain.errors import SignerNotCovering, VersionNotInValidation
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.version import TaxonomyVersion, VersionStatus
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from tests.taxonomy.domain.builders import NOW, TEAM, a_taxonomy

ACTOR, AUTHOR, OTHER = "actor-oid", "author-oid", "other-oid"


class FixedClock:
    def now(self) -> Any:
        return NOW


class RecordingPersistence:
    """The in-memory store, recording when transactions open and close."""

    def __init__(self) -> None:
        self.store = InMemoryPersistence()
        self.events: list[str] = []
        self.writes_open = 0

    @asynccontextmanager
    async def writing(self) -> AsyncIterator[Repositories]:
        self.events.append("write:open")
        self.writes_open += 1
        try:
            async with self.store.writing() as repos:
                yield repos
        finally:
            self.writes_open -= 1
            self.events.append("write:close")

    @asynccontextmanager
    async def reading(self) -> AsyncIterator[Repositories]:
        self.events.append("read:open")
        async with self.store.reading() as repos:
            yield repos
        self.events.append("read:close")

    async def is_reachable(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class RecordingMembership:
    """Grants as the fake does; records each call and fails if a write is open."""

    def __init__(self, persistence: RecordingPersistence) -> None:
        self.grants = InMemoryMembership()
        self._persistence = persistence
        self.during: Callable[[], Awaitable[None]] | None = None

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        assert self._persistence.writes_open == 0, "membership asked inside a write"
        self._persistence.events.append(f"covers:{oid}")
        if self.during is not None:
            during, self.during = self.during, None
            await during()
        return await self.grants.covers(oid, team_id, countries)


@pytest.fixture
def persistence() -> RecordingPersistence:
    return RecordingPersistence()


@pytest.fixture
def membership(persistence: RecordingPersistence) -> RecordingMembership:
    membership = RecordingMembership(persistence)
    for oid in (ACTOR, AUTHOR, OTHER):
        membership.grants.grant(oid, TEAM)
    return membership


async def _seed(persistence: RecordingPersistence, required: int = 1) -> Taxonomy:
    taxonomy = a_taxonomy(required_signatures=required)
    draft = TaxonomyVersion.first_draft(
        id=uuid4(), taxonomy_id=taxonomy.id, now=NOW, author_oid=AUTHOR
    )
    async with persistence.store.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(draft)
    persistence.events.clear()
    return taxonomy


async def _version(persistence: RecordingPersistence, taxonomy: Taxonomy) -> TaxonomyVersion:
    async with persistence.store.reading() as repos:
        found = await repos.versions.get(taxonomy.id, 1)
    assert found is not None
    return found


def _checked_before_writing(events: list[str]) -> None:
    covers = [i for i, e in enumerate(events) if e.startswith("covers:")]
    writes = [i for i, e in enumerate(events) if e == "write:open"]
    assert covers, events
    assert writes, events
    assert max(covers) < min(writes), events
    assert events[0] == "read:open" and events.index("read:close") < min(covers), events


async def test_submit_checks_actor_and_author_before_the_write(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence, required=2)
    handler = SubmitVersionHandler(persistence, membership, FixedClock())
    view = await handler(SubmitVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=1))
    _checked_before_writing(persistence.events)
    assert [e for e in persistence.events if e.startswith("covers")] == [
        f"covers:{ACTOR}",
        f"covers:{AUTHOR}",
    ]
    assert [s.signer_oid for s in view.stage.signatures] == [AUTHOR]
    assert (await _version(persistence, taxonomy)).status is VersionStatus.IN_VALIDATION


async def _submitted(
    persistence: RecordingPersistence, membership: RecordingMembership, required: int
) -> Taxonomy:
    taxonomy = await _seed(persistence, required=required)
    membership.grants.revoke(AUTHOR, TEAM)
    await SubmitVersionHandler(persistence, membership, FixedClock())(
        SubmitVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=1)
    )
    membership.grants.grant(AUTHOR, TEAM)
    persistence.events.clear()
    return taxonomy


async def test_sign_checks_the_snapshot_before_the_write(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _submitted(persistence, membership, required=1)
    handler = SignVersionHandler(persistence, membership, FixedClock())
    view = await handler(SignVersion(actor=OTHER, taxonomy_id=taxonomy.id, version=1))
    _checked_before_writing(persistence.events)
    assert view.version.status is VersionStatus.VALIDATED


async def test_set_active_and_deprecate_check_before_the_write(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _submitted(persistence, membership, required=1)
    await SignVersionHandler(persistence, membership, FixedClock())(
        SignVersion(actor=OTHER, taxonomy_id=taxonomy.id, version=1)
    )
    persistence.events.clear()
    await SetActiveVersionHandler(persistence, membership, FixedClock())(
        SetActiveVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=1)
    )
    _checked_before_writing(persistence.events)
    persistence.events.clear()
    await SetActiveVersionHandler(persistence, membership, FixedClock())(
        SetActiveVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=None)
    )
    persistence.events.clear()
    summary = await DeprecateVersionHandler(persistence, membership, FixedClock())(
        DeprecateVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=1)
    )
    _checked_before_writing(persistence.events)
    assert summary.deprecated_at == NOW


async def test_updating_the_owner_checks_before_the_write(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence)
    new_team = uuid4()
    updated = await UpdateTaxonomyHandler(persistence, membership, FixedClock())(
        UpdateTaxonomy(
            actor=ACTOR,
            taxonomy_id=taxonomy.id,
            content_owner_team_id=new_team,
            countries=frozenset({"CI"}),
        )
    )
    _checked_before_writing(persistence.events)
    assert (updated.content_owner_team_id, updated.countries) == (new_team, frozenset({"CI"}))


async def test_a_refusal_opens_no_write_at_all(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence, required=2)
    membership.grants.revoke(ACTOR, TEAM)
    with pytest.raises(NotAuthorized):
        await SubmitVersionHandler(persistence, membership, FixedClock())(
            SubmitVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=1)
        )
    assert "write:open" not in persistence.events

    await SubmitVersionHandler(persistence, membership, FixedClock())(
        SubmitVersion(actor=AUTHOR, taxonomy_id=taxonomy.id, version=1)
    )
    persistence.events.clear()
    with pytest.raises(SignerNotCovering):
        await SignVersionHandler(persistence, membership, FixedClock())(
            SignVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=1)
        )
    assert "write:open" not in persistence.events


async def test_signing_a_draft_is_refused_before_asking_membership(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence)
    with pytest.raises(VersionNotInValidation):
        await SignVersionHandler(persistence, membership, FixedClock())(
            SignVersion(actor=OTHER, taxonomy_id=taxonomy.id, version=1)
        )
    assert not [e for e in persistence.events if e.startswith(("covers", "write"))]


async def test_an_owner_change_during_the_check_is_a_conflict(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence, required=2)

    async def concurrent_repointing() -> None:
        async with persistence.store.writing() as repos:
            stored = await repos.taxonomies.get(taxonomy.id)
            assert stored is not None
            stored.revise(now=NOW, validation_in_progress=False, content_owner_team_id=uuid4())
            await repos.taxonomies.save(stored)

    membership.during = concurrent_repointing
    with pytest.raises(ConcurrentChange):
        await SubmitVersionHandler(persistence, membership, FixedClock())(
            SubmitVersion(actor=ACTOR, taxonomy_id=taxonomy.id, version=1)
        )
    assert (await _version(persistence, taxonomy)).status is VersionStatus.DRAFT


async def test_a_stage_completed_during_the_check_refuses_the_late_signature(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _submitted(persistence, membership, required=1)

    async def someone_else_completes() -> None:
        await SignVersionHandler(persistence, membership, FixedClock())(
            SignVersion(actor=AUTHOR, taxonomy_id=taxonomy.id, version=1)
        )

    membership.during = someone_else_completes
    with pytest.raises(VersionNotInValidation):
        await SignVersionHandler(persistence, membership, FixedClock())(
            SignVersion(actor=OTHER, taxonomy_id=taxonomy.id, version=1)
        )
    version = await _version(persistence, taxonomy)
    assert version.validation is not None
    assert [s.signer_oid for s in version.validation.signatures] == [AUTHOR]


async def test_editing_checks_coverage_before_the_write(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence)
    add = AsContentOwner(persistence, membership, lambda repos: AddTermHandler(repos.versions))
    term = await add(AddTerm(actor=ACTOR, taxonomy_id=taxonomy.id, version=1, code="A"))
    _checked_before_writing(persistence.events)
    assert (await _version(persistence, taxonomy)).term(term.id).code == "A"


async def test_a_refused_edit_opens_no_write(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence)
    membership.grants.revoke(ACTOR, TEAM)
    open_draft = AsContentOwner(
        persistence,
        membership,
        lambda repos: OpenDraftHandler(repos.taxonomies, repos.versions, FixedClock()),
    )
    with pytest.raises(NotAuthorized):
        await open_draft(OpenDraft(actor=ACTOR, taxonomy_id=taxonomy.id, copy_from_version=1))
    assert "write:open" not in persistence.events


async def test_an_edit_is_refused_when_the_owner_changed_meanwhile(
    persistence: RecordingPersistence, membership: RecordingMembership
) -> None:
    taxonomy = await _seed(persistence)

    async def move_the_team() -> None:
        async with persistence.store.writing() as repos:
            stored = await repos.taxonomies.get(taxonomy.id)
            assert stored is not None
            stored.content_owner_team_id = uuid4()
            await repos.taxonomies.save(stored)

    membership.during = move_the_team
    add = AsContentOwner(persistence, membership, lambda repos: AddTermHandler(repos.versions))
    with pytest.raises(ConcurrentChange):
        await add(AddTerm(actor=ACTOR, taxonomy_id=taxonomy.id, version=1, code="A"))
    assert (await _version(persistence, taxonomy)).terms == ()
