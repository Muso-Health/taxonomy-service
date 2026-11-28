"""The active-version pointer and deprecation. The caller must cover the taxonomy's content
owner team for its countries, checked before the write (see authorization). In the write the
taxonomy is locked first, so activating and deprecating the same taxonomy never interleave."""

from dataclasses import dataclass
from uuid import UUID

from taxonomy.application.authorization import Owner, ensure_content_owner
from taxonomy.application.lookups import existing_taxonomy, existing_version
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.version import VersionSummary


async def _checked_owner(
    persistence: Persistence, membership: Membership, actor: str, taxonomy_id: UUID
) -> Owner:
    async with persistence.reading() as repos:
        owner = Owner.of(await existing_taxonomy(repos.taxonomies, taxonomy_id))
    await ensure_content_owner(membership, actor, owner)
    return owner


@dataclass(frozen=True, slots=True)
class SetActiveVersion:
    """`version=None` clears the active version."""

    actor: str
    taxonomy_id: UUID
    version: int | None


class SetActiveVersionHandler:
    """Promotes or rolls back: any validated, not deprecated version of the taxonomy."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SetActiveVersion) -> Taxonomy:
        owner = await _checked_owner(
            self._persistence, self._membership, command.actor, command.taxonomy_id
        )
        async with self._persistence.writing() as repos:
            taxonomy = await existing_taxonomy(repos.taxonomies, command.taxonomy_id)
            owner.ensure_still(taxonomy)
            target = (
                await existing_version(repos.versions, taxonomy.id, command.version)
                if command.version is not None
                else None
            )
            taxonomy.set_active(target, now=self._clock.now())
            await repos.taxonomies.save(taxonomy)
        return taxonomy


@dataclass(frozen=True, slots=True)
class DeprecateVersion:
    actor: str
    taxonomy_id: UUID
    version: int


class DeprecateVersionHandler:
    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: DeprecateVersion) -> VersionSummary:
        owner = await _checked_owner(
            self._persistence, self._membership, command.actor, command.taxonomy_id
        )
        async with self._persistence.writing() as repos:
            taxonomy = await existing_taxonomy(repos.taxonomies, command.taxonomy_id)
            owner.ensure_still(taxonomy)
            version = await existing_version(repos.versions, taxonomy.id, command.version)
            version.deprecate(now=self._clock.now(), active_version_id=taxonomy.active_version_id)
            await repos.versions.save(version)
        return version.summary()
