"""The active-version pointer and deprecation. The caller must cover the taxonomy's content
owner team for its countries. The taxonomy is locked first, so activating and deprecating
the same taxonomy never interleave."""

from dataclasses import dataclass
from uuid import UUID

from taxonomy.application.authorization import ensure_content_owner
from taxonomy.application.lookups import existing_taxonomy, existing_version
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.version import VersionSummary
from taxonomy.domain.repositories import TaxonomyRepository, TaxonomyVersionRepository


@dataclass(frozen=True, slots=True)
class SetActiveVersion:
    """`version=None` clears the active version."""

    actor: str
    taxonomy_id: UUID
    version: int | None


class SetActiveVersionHandler:
    """Promotes or rolls back: any validated, not deprecated version of the taxonomy."""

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

    async def __call__(self, command: SetActiveVersion) -> Taxonomy:
        taxonomy = await existing_taxonomy(self._taxonomies, command.taxonomy_id)
        await ensure_content_owner(self._membership, command.actor, taxonomy)
        target = (
            await existing_version(self._versions, taxonomy.id, command.version)
            if command.version is not None
            else None
        )
        taxonomy.set_active(target, now=self._clock.now())
        await self._taxonomies.save(taxonomy)
        return taxonomy


@dataclass(frozen=True, slots=True)
class DeprecateVersion:
    actor: str
    taxonomy_id: UUID
    version: int


class DeprecateVersionHandler:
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

    async def __call__(self, command: DeprecateVersion) -> VersionSummary:
        taxonomy = await existing_taxonomy(self._taxonomies, command.taxonomy_id)
        await ensure_content_owner(self._membership, command.actor, taxonomy)
        version = await existing_version(self._versions, taxonomy.id, command.version)
        version.deprecate(now=self._clock.now(), active_version_id=taxonomy.active_version_id)
        await self._versions.save(version)
        return version.summary()
