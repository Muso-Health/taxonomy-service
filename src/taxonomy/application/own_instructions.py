"""Use cases on own instructions and the bodies of their drafts. The writes on existing own
instructions run through AsOwnInstructionsOwner, which gives them the locked resource."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.errors import (
    NoActiveOwnInstructionsVersion,
    NoActiveOwnInstructionsVersionToCopy,
    OwnInstructionsVersionNotFound,
)
from taxonomy.application.own_instructions_authorization import (
    covers_team,
    ensure_own_instructions_owner,
    existing_own_instructions,
    existing_own_instructions_version,
)
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import (
    OwnInstructionsVersion,
    OwnInstructionsVersionSummary,
)
from taxonomy.domain.repositories import OwnInstructionsRepository, OwnInstructionsVersionRepository


@dataclass(frozen=True, slots=True)
class CreateOwnInstructions:
    """`body`: None, to be written later."""

    actor: str
    key: str
    name: str
    description: str
    content_owner_team_id: UUID
    body: str | None = None
    actor_display_name: str | None = None


@dataclass(frozen=True, slots=True)
class CreatedOwnInstructions:
    own_instructions: OwnInstructions
    draft: OwnInstructionsVersionSummary


class CreateOwnInstructionsHandler:
    """Creates the own instructions and their first draft (version 1), authored by the
    caller, who must cover the content owner team they assign (asked with no transaction open;
    403 otherwise, nothing created). The input is validated before membership is asked."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: CreateOwnInstructions) -> CreatedOwnInstructions:
        now = self._clock.now()
        aggregate = OwnInstructions.create(
            id=uuid4(),
            key=command.key,
            name=command.name,
            description=command.description,
            content_owner_team_id=command.content_owner_team_id,
            now=now,
        )
        draft = OwnInstructionsVersion.first_draft(
            id=uuid4(),
            own_instructions_id=aggregate.id,
            now=now,
            body=command.body,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await ensure_own_instructions_owner(
            self._membership, command.actor, aggregate.content_owner_team_id
        )
        async with self._persistence.writing() as repos:
            await repos.own_instructions.add(aggregate)
            await repos.own_instructions_versions.add(draft)
        return CreatedOwnInstructions(own_instructions=aggregate, draft=draft.summary())


@dataclass(frozen=True, slots=True)
class OpenOwnInstructionsDraft:
    """`copy_from_version`: the version whose body the draft copies; None: the active one."""

    actor: str
    key: str
    copy_from_version: int | None = None
    label: str | None = None
    actor_display_name: str | None = None


class OpenOwnInstructionsDraftWrite:
    """Opens the next draft with a version's body: the given version, else the active one.
    Refused while a version is open, naming it."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self, repos: Repositories, aggregate: OwnInstructions, command: OpenOwnInstructionsDraft
    ) -> OwnInstructionsVersionSummary:
        existing = await repos.own_instructions_versions.summaries(aggregate.id)
        OwnInstructionsVersion.ensure_none_open(existing)
        draft = OwnInstructionsVersion.next_draft(
            id=uuid4(),
            own_instructions_id=aggregate.id,
            existing=existing,
            now=self._clock.now(),
            copy_of=await self._source(repos, aggregate, command.copy_from_version),
            label=command.label,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await repos.own_instructions_versions.add(draft)
        return draft.summary()

    async def _source(
        self, repos: Repositories, aggregate: OwnInstructions, number: int | None
    ) -> OwnInstructionsVersion:
        if number is not None:
            return await existing_own_instructions_version(
                repos.own_instructions_versions, aggregate, number
            )
        active = (
            await repos.own_instructions_versions.get_by_id(aggregate.active_version_id)
            if aggregate.active_version_id is not None
            else None
        )
        if active is None:
            raise NoActiveOwnInstructionsVersionToCopy(aggregate.key)
        return active


@dataclass(frozen=True, slots=True)
class EditOwnInstructionsBody:
    actor: str
    key: str
    version: int
    body: str


async def edit_own_instructions_body(
    repos: Repositories, aggregate: OwnInstructions, command: EditOwnInstructionsBody
) -> OwnInstructionsVersionSummary:
    version = await existing_own_instructions_version(
        repos.own_instructions_versions, aggregate, command.version
    )
    version.edit_body(command.body)
    await repos.own_instructions_versions.save(version)
    return version.summary()


@dataclass(frozen=True, slots=True)
class GetOwnInstructionsDetail:
    actor: str
    key: str


@dataclass(frozen=True, slots=True)
class OwnInstructionsDetail:
    own_instructions: OwnInstructions
    versions: tuple[OwnInstructionsVersionSummary, ...]
    can_edit: bool

    @property
    def active_version(self) -> int | None:
        active = self.own_instructions.active_version_id
        return next((v.version for v in self.versions if v.id == active), None)


class OwnInstructionsDetailReader:
    """Own instructions with their versions, and whether the caller may edit them."""

    def __init__(self, persistence: Persistence, membership: Membership) -> None:
        self._persistence = persistence
        self._membership = membership

    async def __call__(self, request: GetOwnInstructionsDetail) -> OwnInstructionsDetail:
        async with self._persistence.reading() as repos:
            aggregate = await existing_own_instructions(repos.own_instructions, request.key)
            versions = await repos.own_instructions_versions.summaries(aggregate.id)
        can_edit = await covers_team(
            self._membership, request.actor, aggregate.content_owner_team_id
        )
        return OwnInstructionsDetail(
            own_instructions=aggregate, versions=tuple(versions), can_edit=can_edit
        )


@dataclass(frozen=True, slots=True)
class ResolveOwnInstructions:
    """`version`: a version number, or None for the active version."""

    key: str
    version: int | None = None


@dataclass(frozen=True, slots=True)
class ResolvedOwnInstructions:
    own_instructions: OwnInstructions
    version: OwnInstructionsVersionSummary


class ResolveOwnInstructionsReader:
    """Own instructions with one of their versions (by number, or the active one), for backend
    consumers, who only ever consume validated content: a version not validated is not
    found, exactly like a missing one. A deprecated version is still read by number."""

    def __init__(
        self,
        own_instructions: OwnInstructionsRepository,
        versions: OwnInstructionsVersionRepository,
    ) -> None:
        self._own_instructions = own_instructions
        self._versions = versions

    async def __call__(self, request: ResolveOwnInstructions) -> ResolvedOwnInstructions:
        aggregate = await existing_own_instructions(self._own_instructions, request.key)
        if request.version is None:
            version = (
                await self._versions.get_by_id(aggregate.active_version_id)
                if aggregate.active_version_id is not None
                else None
            )
            if version is None:
                raise NoActiveOwnInstructionsVersion(aggregate.key)
        else:
            version = await existing_own_instructions_version(
                self._versions, aggregate, request.version
            )
            if not version.is_validated:
                raise OwnInstructionsVersionNotFound(aggregate.key, request.version)
        return ResolvedOwnInstructions(own_instructions=aggregate, version=version.summary())
