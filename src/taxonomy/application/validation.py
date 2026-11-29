"""Validation use cases: submit a draft, sign its content_owner stage, read the validation."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.authorization import Owner, ensure_content_owner
from taxonomy.application.errors import NoValidation
from taxonomy.application.lookups import existing_taxonomy, existing_version
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence
from taxonomy.domain.errors import SignerNotCovering
from taxonomy.domain.model.validation import ValidationStage
from taxonomy.domain.model.version import TaxonomyVersion, VersionStatus, VersionSummary
from taxonomy.domain.repositories import TaxonomyVersionRepository


@dataclass(frozen=True, slots=True)
class ValidationView:
    version: VersionSummary
    stage: ValidationStage


def view_of(version: TaxonomyVersion) -> ValidationView:
    if version.validation is None:
        raise NoValidation(version.version)
    return ValidationView(version=version.summary(), stage=version.validation)


@dataclass(frozen=True, slots=True)
class SubmitVersion:
    """`actor_display_name`: the caller's name from their token; it names the author's
    signature only when the caller is the author (otherwise the author's name is unknown)."""

    actor: str
    taxonomy_id: UUID
    version: int
    actor_display_name: str | None = None


class SubmitVersionHandler:
    """The caller must cover the content owner team for the taxonomy's countries. The draft's
    author signs at once when the membership port says they cover it. Both are asked from a
    read, before the write; the write re-checks the owner and (in the domain) the draft."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SubmitVersion) -> ValidationView:
        async with self._persistence.reading() as repos:
            taxonomy = await existing_taxonomy(repos.taxonomies, command.taxonomy_id)
            version = await existing_version(repos.versions, taxonomy.id, command.version)
        owner = Owner.of(taxonomy)
        await ensure_content_owner(self._membership, command.actor, owner)
        author = version.author_oid
        author_covers = (
            author is not None
            and version.status is VersionStatus.DRAFT
            and await self._membership.covers(author, owner.team_id, owner.countries)
        )
        async with self._persistence.writing() as repos:
            taxonomy = await existing_taxonomy(repos.taxonomies, command.taxonomy_id)
            owner.ensure_still(taxonomy)
            version = await existing_version(repos.versions, taxonomy.id, command.version)
            version.submit(
                stage_id=uuid4(),
                taxonomy=taxonomy,
                now=self._clock.now(),
                author_covers=author_covers,
                author_display_name=(
                    command.actor_display_name if command.actor == version.author_oid else None
                ),
            )
            await repos.versions.save(version)
        return view_of(version)


@dataclass(frozen=True, slots=True)
class SignVersion:
    actor: str
    taxonomy_id: UUID
    version: int
    actor_display_name: str | None = None


class SignVersionHandler:
    """The caller signs the open stage. The rules keep their order: the version is in
    validation (from a read), the caller covers the stage's SNAPSHOT team and countries
    (asked with no transaction open), then the write re-checks the status and records the
    signature, completing the stage when it is the last one needed."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SignVersion) -> ValidationView:
        async with self._persistence.reading() as repos:
            version = await existing_version(repos.versions, command.taxonomy_id, command.version)
        stage = version.ensure_signable()
        if not await self._membership.covers(command.actor, stage.team_id, stage.countries):
            raise SignerNotCovering(command.actor)
        async with self._persistence.writing() as repos:
            version = await existing_version(repos.versions, command.taxonomy_id, command.version)
            # A version has one stage for good: still in validation means the same snapshot.
            version.sign(
                signer_oid=command.actor,
                now=self._clock.now(),
                covers=True,
                signer_display_name=command.actor_display_name,
            )
            await repos.versions.save(version)
        return view_of(version)


@dataclass(frozen=True, slots=True)
class GetValidation:
    taxonomy_id: UUID
    version: int


class GetValidationReader:
    def __init__(self, versions: TaxonomyVersionRepository) -> None:
        self._versions = versions

    async def __call__(self, request: GetValidation) -> ValidationView:
        version = await existing_version(self._versions, request.taxonomy_id, request.version)
        return view_of(version)
