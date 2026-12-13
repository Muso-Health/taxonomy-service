"""Own instructions validation (submit, sign, read), the active-version pointer and
deprecation, under the prompts' rules: membership is asked before the write, and the resource
is locked first."""

from dataclasses import dataclass
from uuid import uuid4

from taxonomy.application.errors import NoValidation
from taxonomy.application.own_instructions_authorization import (
    covers_team,
    ensure_own_instructions_owner,
    ensure_still_owned_by,
    existing_own_instructions,
    existing_own_instructions_version,
)
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.domain.errors import OwnInstructionsSignerNotCovering
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import (
    OwnInstructionsValidationStage,
    OwnInstructionsVersion,
    OwnInstructionsVersionSummary,
)
from taxonomy.domain.repositories import OwnInstructionsRepository, OwnInstructionsVersionRepository


@dataclass(frozen=True, slots=True)
class OwnInstructionsValidationView:
    key: str
    version: OwnInstructionsVersionSummary
    stage: OwnInstructionsValidationStage


def _view(
    aggregate: OwnInstructions,
    version: OwnInstructionsVersion,
    stage: OwnInstructionsValidationStage,
) -> OwnInstructionsValidationView:
    return OwnInstructionsValidationView(key=aggregate.key, version=version.summary(), stage=stage)


@dataclass(frozen=True, slots=True)
class SubmitOwnInstructionsVersion:
    actor: str
    key: str
    version: int


class SubmitOwnInstructionsVersionHandler:
    """The caller must cover the content owner team. The draft's author signs at once when
    covering it, under the name recorded when the draft was opened. Both are asked from a
    read, before the write; the write re-checks the owner and (in the domain) the draft."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(
        self, command: SubmitOwnInstructionsVersion
    ) -> OwnInstructionsValidationView:
        async with self._persistence.reading() as repos:
            aggregate = await existing_own_instructions(repos.own_instructions, command.key)
            version = await existing_own_instructions_version(
                repos.own_instructions_versions, aggregate, command.version
            )
        team_id = aggregate.content_owner_team_id
        await ensure_own_instructions_owner(self._membership, command.actor, team_id)
        author = version.author_oid
        author_covers = (
            author is not None
            and version.is_editable
            and await covers_team(self._membership, author, team_id)
        )
        async with self._persistence.writing() as repos:
            aggregate = await existing_own_instructions(repos.own_instructions, command.key)
            ensure_still_owned_by(aggregate, team_id)
            version = await existing_own_instructions_version(
                repos.own_instructions_versions, aggregate, command.version
            )
            stage = version.submit(
                stage_id=uuid4(),
                own_instructions=aggregate,
                now=self._clock.now(),
                author_covers=author_covers,
            )
            await repos.own_instructions_versions.save(version)
        return _view(aggregate, version, stage)


@dataclass(frozen=True, slots=True)
class SignOwnInstructionsVersion:
    actor: str
    key: str
    version: int
    actor_display_name: str | None = None


class SignOwnInstructionsVersionHandler:
    """The caller signs the open stage: the version is in validation (from a read), the
    caller covers the stage's SNAPSHOT team (asked with no transaction open), then the write
    re-checks the status and records the signature (one per user)."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SignOwnInstructionsVersion) -> OwnInstructionsValidationView:
        async with self._persistence.reading() as repos:
            aggregate = await existing_own_instructions(repos.own_instructions, command.key)
            version = await existing_own_instructions_version(
                repos.own_instructions_versions, aggregate, command.version
            )
        stage = version.ensure_signable()
        if not await covers_team(self._membership, command.actor, stage.team_id):
            raise OwnInstructionsSignerNotCovering(command.actor)
        async with self._persistence.writing() as repos:
            aggregate = await existing_own_instructions(repos.own_instructions, command.key)
            version = await existing_own_instructions_version(
                repos.own_instructions_versions, aggregate, command.version
            )
            # A version has one stage for good: still in validation means the same snapshot.
            stage = version.sign(
                signer_oid=command.actor,
                now=self._clock.now(),
                covers=True,
                signer_display_name=command.actor_display_name,
            )
            await repos.own_instructions_versions.save(version)
        return _view(aggregate, version, stage)


@dataclass(frozen=True, slots=True)
class GetOwnInstructionsValidation:
    key: str
    version: int


class GetOwnInstructionsValidationReader:
    """A version's validation stage and signatures; a version never submitted has none."""

    def __init__(
        self,
        own_instructions: OwnInstructionsRepository,
        versions: OwnInstructionsVersionRepository,
    ) -> None:
        self._own_instructions = own_instructions
        self._versions = versions

    async def __call__(
        self, request: GetOwnInstructionsValidation
    ) -> OwnInstructionsValidationView:
        aggregate = await existing_own_instructions(self._own_instructions, request.key)
        version = await existing_own_instructions_version(
            self._versions, aggregate, request.version
        )
        if version.validation is None:
            raise NoValidation(version.version)
        return _view(aggregate, version, version.validation)


@dataclass(frozen=True, slots=True)
class SetActiveOwnInstructionsVersion:
    """`version=None` clears the active version."""

    actor: str
    key: str
    version: int | None


class SetActiveOwnInstructionsVersionWrite:
    """Promotes or rolls back (any validated, not deprecated version), or clears."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self,
        repos: Repositories,
        aggregate: OwnInstructions,
        command: SetActiveOwnInstructionsVersion,
    ) -> OwnInstructions:
        target = (
            await existing_own_instructions_version(
                repos.own_instructions_versions, aggregate, command.version
            )
            if command.version is not None
            else None
        )
        aggregate.set_active(target, now=self._clock.now())
        await repos.own_instructions.save(aggregate)
        return aggregate


@dataclass(frozen=True, slots=True)
class DeprecateOwnInstructionsVersion:
    actor: str
    key: str
    version: int


class DeprecateOwnInstructionsVersionWrite:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self,
        repos: Repositories,
        aggregate: OwnInstructions,
        command: DeprecateOwnInstructionsVersion,
    ) -> OwnInstructionsVersionSummary:
        version = await existing_own_instructions_version(
            repos.own_instructions_versions, aggregate, command.version
        )
        version.deprecate(now=self._clock.now(), active_version_id=aggregate.active_version_id)
        await repos.own_instructions_versions.save(version)
        return version.summary()
