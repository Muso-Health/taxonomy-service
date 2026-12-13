"""The own instructions use cases on the in-memory adapters: the whole lifecycle, coverage
asked of membership before any write opens (403, nothing written), and the backend read."""

from collections.abc import AsyncIterator, Set
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import pytest

from taxonomy.application.errors import (
    NoActiveOwnInstructionsVersion,
    NoActiveOwnInstructionsVersionToCopy,
    NoValidation,
    OwnInstructionsConcurrentChange,
    OwnInstructionsNotAuthorized,
    OwnInstructionsNotFound,
    OwnInstructionsVersionNotFound,
)
from taxonomy.application.own_instructions import (
    CreateOwnInstructions,
    CreateOwnInstructionsHandler,
    EditOwnInstructionsBody,
    GetOwnInstructionsDetail,
    OpenOwnInstructionsDraft,
    OpenOwnInstructionsDraftWrite,
    OwnInstructionsDetailReader,
    ResolveOwnInstructions,
    ResolveOwnInstructionsReader,
    edit_own_instructions_body,
)
from taxonomy.application.own_instructions_authorization import AsOwnInstructionsOwner
from taxonomy.application.own_instructions_governance import (
    DeprecateOwnInstructionsVersion,
    DeprecateOwnInstructionsVersionWrite,
    GetOwnInstructionsValidation,
    GetOwnInstructionsValidationReader,
    SetActiveOwnInstructionsVersion,
    SetActiveOwnInstructionsVersionWrite,
    SignOwnInstructionsVersion,
    SignOwnInstructionsVersionHandler,
    SubmitOwnInstructionsVersion,
    SubmitOwnInstructionsVersionHandler,
)
from taxonomy.application.ports.persistence import Repositories
from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    InvalidOwnInstructionsBody,
    OwnInstructionsKeyAlreadyUsed,
    OwnInstructionsSignerNotCovering,
    VersionAlreadyOpen,
    VersionNotActivatable,
    VersionNotEditable,
)
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from tests.taxonomy.domain.builders import NOW, TEAM

ACTOR, OTHER = "actor-oid", "other-oid"
KEY = "entities"
BODY = "malaria: palu; paludisme\nfever: fièvre\n"
OTHER_BODY = "cough: toux\n"


class FixedClock:
    def now(self) -> Any:
        return NOW


class Store:
    """The in-memory store, counting the write transactions open."""

    def __init__(self) -> None:
        self.inner = InMemoryPersistence()
        self.writes_open = 0
        self.writes = 0

    @asynccontextmanager
    async def writing(self) -> AsyncIterator[Repositories]:
        self.writes_open += 1
        self.writes += 1
        try:
            async with self.inner.writing() as repos:
                yield repos
        finally:
            self.writes_open -= 1

    @asynccontextmanager
    async def reading(self) -> AsyncIterator[Repositories]:
        async with self.inner.reading() as repos:
            yield repos

    async def is_reachable(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class CheckedMembership(InMemoryMembership):
    """Fails the test if asked while a write transaction is open."""

    def __init__(self, store: Store) -> None:
        super().__init__()
        self.store = store
        self.asked: list[tuple[str, frozenset[str]]] = []

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        assert self.store.writes_open == 0, "membership asked inside a write"
        self.asked.append((oid, frozenset(countries)))
        return await super().covers(oid, team_id, countries)


class World:
    def __init__(self) -> None:
        self.store = Store()
        self.membership = CheckedMembership(self.store)
        self.membership.grant(ACTOR, TEAM)
        self.clock = FixedClock()

    async def create(self, body: str | None = BODY, actor: str = ACTOR) -> None:
        handler = CreateOwnInstructionsHandler(self.store, self.membership, self.clock)
        await handler(
            CreateOwnInstructions(
                actor=actor,
                key=KEY,
                name="Entities",
                description="The dictionary",
                content_owner_team_id=TEAM,
                body=body,
                actor_display_name="Actor",
            )
        )

    def as_owner(self, write: Any) -> Any:
        return AsOwnInstructionsOwner(self.store, self.membership, write)

    async def submit(self, version: int, actor: str = ACTOR) -> Any:
        handler = SubmitOwnInstructionsVersionHandler(self.store, self.membership, self.clock)
        return await handler(SubmitOwnInstructionsVersion(actor=actor, key=KEY, version=version))

    async def sign(self, version: int, actor: str) -> Any:
        handler = SignOwnInstructionsVersionHandler(self.store, self.membership, self.clock)
        return await handler(
            SignOwnInstructionsVersion(
                actor=actor, key=KEY, version=version, actor_display_name="Signer"
            )
        )

    async def edit(self, version: int, body: str, actor: str = ACTOR) -> Any:
        return await self.as_owner(edit_own_instructions_body)(
            EditOwnInstructionsBody(actor=actor, key=KEY, version=version, body=body)
        )

    async def open_draft(self, copy_from: int | None = None, actor: str = ACTOR) -> Any:
        return await self.as_owner(OpenOwnInstructionsDraftWrite(self.clock))(
            OpenOwnInstructionsDraft(actor=actor, key=KEY, copy_from_version=copy_from)
        )

    async def activate(self, version: int | None, actor: str = ACTOR) -> Any:
        return await self.as_owner(SetActiveOwnInstructionsVersionWrite(self.clock))(
            SetActiveOwnInstructionsVersion(actor=actor, key=KEY, version=version)
        )

    async def deprecate(self, version: int, actor: str = ACTOR) -> Any:
        return await self.as_owner(DeprecateOwnInstructionsVersionWrite(self.clock))(
            DeprecateOwnInstructionsVersion(actor=actor, key=KEY, version=version)
        )

    async def resolve(self, version: int | None = None) -> Any:
        async with self.store.reading() as repos:
            reader = ResolveOwnInstructionsReader(
                repos.own_instructions, repos.own_instructions_versions
            )
            return await reader(ResolveOwnInstructions(KEY, version))

    async def detail(self, actor: str = ACTOR) -> Any:
        reader = OwnInstructionsDetailReader(self.store, self.membership)
        return await reader(GetOwnInstructionsDetail(actor=actor, key=KEY))

    async def validation(self, version: int) -> Any:
        async with self.store.reading() as repos:
            reader = GetOwnInstructionsValidationReader(
                repos.own_instructions, repos.own_instructions_versions
            )
            return await reader(GetOwnInstructionsValidation(key=KEY, version=version))


@pytest.fixture
def world() -> World:
    return World()


async def test_end_to_end_create_submit_activate_and_read(world: World) -> None:
    await world.create()
    view = await world.submit(1)
    assert view.version.status is VersionStatus.VALIDATED
    assert [(s.signer_oid, s.signer_display_name) for s in view.stage.signatures] == [
        (ACTOR, "Actor")
    ]
    aggregate = await world.activate(1)
    assert aggregate.active_version_id == view.version.id
    resolved = await world.resolve()
    assert (resolved.own_instructions.key, resolved.version.version) == (KEY, 1)
    assert resolved.version.body == BODY
    # Own instructions are global: every check asks for every country.
    assert {countries for _, countries in world.membership.asked} == {frozenset()}


async def test_create_needs_coverage_and_writes_nothing_otherwise(world: World) -> None:
    with pytest.raises(OwnInstructionsNotAuthorized):
        await world.create(actor=OTHER)
    assert world.store.writes == 0
    with pytest.raises(OwnInstructionsNotFound):
        await world.detail()


async def test_create_validates_the_body_before_asking_membership(world: World) -> None:
    with pytest.raises(InvalidOwnInstructionsBody):
        await world.create(body="no colon here")
    assert world.membership.asked == [] and world.store.writes == 0


async def test_a_key_is_used_once(world: World) -> None:
    await world.create()
    with pytest.raises(OwnInstructionsKeyAlreadyUsed):
        await world.create()


async def test_the_detail_lists_versions_and_whether_the_caller_may_edit(world: World) -> None:
    await world.create(body=None)
    mine, theirs = await world.detail(), await world.detail(actor=OTHER)
    assert (mine.can_edit, theirs.can_edit) == (True, False)
    assert [(v.version, v.body) for v in mine.versions] == [(1, "")]
    assert mine.active_version is None


async def test_a_draft_is_written_later_then_edited_until_submitted(world: World) -> None:
    await world.create(body=None)
    edited = await world.edit(1, OTHER_BODY)
    assert edited.body == OTHER_BODY
    with pytest.raises(InvalidOwnInstructionsBody):
        await world.edit(1, "a: x\na: y")
    await world.submit(1)
    with pytest.raises(VersionNotEditable):
        await world.edit(1, BODY)


async def test_writes_need_coverage_and_change_nothing_otherwise(world: World) -> None:
    await world.create()
    writes = world.store.writes
    for attempt in (
        world.edit(1, OTHER_BODY, actor=OTHER),
        world.submit(1, actor=OTHER),
        world.open_draft(actor=OTHER),
        world.activate(None, actor=OTHER),
        world.deprecate(1, actor=OTHER),
    ):
        with pytest.raises(OwnInstructionsNotAuthorized):
            await attempt
    assert world.store.writes == writes
    assert (await world.detail()).versions[0].body == BODY


async def test_drafts_copy_the_active_version_or_a_named_one(world: World) -> None:
    await world.create()
    await world.submit(1)
    with pytest.raises(NoActiveOwnInstructionsVersionToCopy):
        await world.open_draft()
    second = await world.open_draft(copy_from=1)
    assert (second.version, second.body, second.status) == (2, BODY, VersionStatus.DRAFT)
    with pytest.raises(VersionAlreadyOpen):
        await world.open_draft(copy_from=1)
    await world.edit(2, OTHER_BODY)
    await world.submit(2)
    await world.activate(2)
    third = await world.open_draft()
    assert (third.version, third.body) == (3, OTHER_BODY)
    with pytest.raises(OwnInstructionsVersionNotFound):
        await world.edit(9, BODY)


async def test_an_uncovering_author_leaves_the_stage_to_a_signer(world: World) -> None:
    await world.create()
    world.membership.revoke(ACTOR, TEAM)
    world.membership.grant(OTHER, TEAM)
    view = await world.submit(1, actor=OTHER)
    assert (view.version.status, view.stage.signatures) == (VersionStatus.IN_VALIDATION, ())
    with pytest.raises(OwnInstructionsSignerNotCovering):
        await world.sign(1, ACTOR)
    signed = await world.sign(1, OTHER)
    assert signed.version.status is VersionStatus.VALIDATED
    assert [(s.signer_oid, s.signer_display_name) for s in signed.stage.signatures] == [
        (OTHER, "Signer")
    ]
    assert (await world.validation(1)).stage == signed.stage


async def test_a_version_never_submitted_has_no_validation(world: World) -> None:
    await world.create()
    with pytest.raises(NoValidation):
        await world.validation(1)


async def test_activation_rolls_back_clears_and_refuses_unvalidated(world: World) -> None:
    await world.create()
    await world.submit(1)
    await world.open_draft(copy_from=1)
    with pytest.raises(VersionNotActivatable):
        await world.activate(2)
    await world.edit(2, OTHER_BODY)
    await world.submit(2)
    for target in (2, 1, None):
        aggregate = await world.activate(target)
        assert (aggregate.active_version_id is None) == (target is None)
    with pytest.raises(NoActiveOwnInstructionsVersion):
        await world.resolve()


async def test_deprecation_spares_the_active_version(world: World) -> None:
    await world.create()
    await world.submit(1)
    await world.activate(1)
    with pytest.raises(ActiveVersionDeprecation):
        await world.deprecate(1)
    await world.activate(None)
    deprecated = await world.deprecate(1)
    assert deprecated.deprecated_at == NOW
    with pytest.raises(VersionNotActivatable):
        await world.activate(1)


async def test_the_backend_reads_validated_versions_only(world: World) -> None:
    await world.create()
    with pytest.raises(OwnInstructionsVersionNotFound):
        await world.resolve(1)  # a draft
    await world.submit(1)
    await world.open_draft(copy_from=1)
    with pytest.raises(OwnInstructionsVersionNotFound):
        await world.resolve(2)  # a draft
    with pytest.raises(OwnInstructionsVersionNotFound):
        await world.resolve(3)  # missing
    await world.deprecate(1)
    served = await world.resolve(1)  # deprecated, still served by number
    assert (served.version.version, served.version.status) == (1, VersionStatus.VALIDATED)
    assert served.version.deprecated_at == NOW
    async with world.store.reading() as repos:
        reader = ResolveOwnInstructionsReader(
            repos.own_instructions, repos.own_instructions_versions
        )
        with pytest.raises(OwnInstructionsNotFound):
            await reader(ResolveOwnInstructions("other"))


async def test_the_write_rechecks_the_owner_it_checked(world: World) -> None:
    await world.create()

    async def move_owner(repos: Repositories) -> None:
        aggregate = await repos.own_instructions.get(KEY)
        assert aggregate is not None
        aggregate.content_owner_team_id = UUID(int=7)
        aggregate.updated_at = NOW
        # The repository saves only the pointer; move the owner in the store itself.
        world.store.inner._state.own_instructions[aggregate.id] = aggregate

    class MovingMembership(CheckedMembership):
        async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
            answer = await super().covers(oid, team_id, countries)
            async with world.store.inner.writing() as repos:
                await move_owner(repos)
            return answer

    moving = MovingMembership(world.store)
    moving.grant(ACTOR, TEAM)
    write = AsOwnInstructionsOwner(world.store, moving, edit_own_instructions_body)
    with pytest.raises(OwnInstructionsConcurrentChange):
        await write(EditOwnInstructionsBody(actor=ACTOR, key=KEY, version=1, body=OTHER_BODY))
