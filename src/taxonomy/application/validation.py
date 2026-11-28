"""Validation use cases: submit a draft, sign its content_owner stage, read the validation."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.authorization import ensure_content_owner
from taxonomy.application.errors import NoValidation
from taxonomy.application.lookups import existing_taxonomy, existing_version
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.domain.model.validation import ValidationStage
from taxonomy.domain.model.version import TaxonomyVersion, VersionStatus, VersionSummary
from taxonomy.domain.repositories import TaxonomyRepository, TaxonomyVersionRepository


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
    actor: str
    taxonomy_id: UUID
    version: int


class SubmitVersionHandler:
    """The caller must cover the content owner team for the taxonomy's countries. The draft's
    author signs at once when the membership port says they cover the stage's team."""

    def __init__(
        self,
        taxonomies: TaxonomyRepository,
        versions: TaxonomyVersionRepository,
        membership: Membership,
        clock: Clock,
    ) -> None:
        self._taxonomies = taxonomies
        self._versions = versions
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SubmitVersion) -> ValidationView:
        taxonomy = await existing_taxonomy(self._taxonomies, command.taxonomy_id)
        await ensure_content_owner(self._membership, command.actor, taxonomy)
        version = await existing_version(self._versions, command.taxonomy_id, command.version)
        author = version.author_oid
        author_covers = (
            author is not None
            and version.status is VersionStatus.DRAFT
            and await self._membership.covers(
                author, taxonomy.content_owner_team_id, taxonomy.countries
            )
        )
        version.submit(
            stage_id=uuid4(), taxonomy=taxonomy, now=self._clock.now(), author_covers=author_covers
        )
        await self._versions.save(version)
        return view_of(version)


@dataclass(frozen=True, slots=True)
class SignVersion:
    actor: str
    taxonomy_id: UUID
    version: int


class SignVersionHandler:
    """The caller signs the open stage. Coverage is checked against the stage's SNAPSHOT
    team and countries, after the version is known to be in validation."""

    def __init__(
        self, versions: TaxonomyVersionRepository, membership: Membership, clock: Clock
    ) -> None:
        self._versions = versions
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SignVersion) -> ValidationView:
        version = await existing_version(self._versions, command.taxonomy_id, command.version)
        stage = version.validation
        covers = (
            stage is not None
            and version.status is VersionStatus.IN_VALIDATION
            and await self._membership.covers(command.actor, stage.team_id, stage.countries)
        )
        version.sign(signer_oid=command.actor, now=self._clock.now(), covers=covers)
        await self._versions.save(version)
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
