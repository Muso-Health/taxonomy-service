"""Write use cases on taxonomies and their versions."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.authorization import Owner, ensure_content_owner
from taxonomy.application.errors import NoActiveVersionToCopy
from taxonomy.application.lookups import existing_taxonomy, existing_version
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence
from taxonomy.application.queries import VersionContent, content_of
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import UNSET, Unset
from taxonomy.domain.model.version import TaxonomyVersion, VersionStatus, VersionSummary
from taxonomy.domain.repositories import TaxonomyRepository, TaxonomyVersionRepository


@dataclass(frozen=True, slots=True)
class CreateTaxonomy:
    """`actor_display_name`: the caller's name from their token, kept as the draft author's."""

    actor: str
    slug: str | None
    name: str
    description: str
    countries: frozenset[str]
    content_owner_team_id: UUID
    required_signatures: int = 1
    actor_display_name: str | None = None


@dataclass(frozen=True, slots=True)
class CreatedTaxonomy:
    taxonomy: Taxonomy
    draft: VersionSummary


class CreateTaxonomyHandler:
    """Creates the taxonomy and its first draft (version 1, an empty tree), authored by the
    caller, who must cover the content owner team they assign for the countries they assign
    (the editing coverage check, asked with no transaction open; 403 otherwise, nothing
    created). The taxonomy is built (and its input validated) before membership is asked."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: CreateTaxonomy) -> CreatedTaxonomy:
        now = self._clock.now()
        taxonomy = Taxonomy.create(
            id=uuid4(),
            slug=command.slug,
            name=command.name,
            description=command.description,
            countries=command.countries,
            content_owner_team_id=command.content_owner_team_id,
            required_signatures=command.required_signatures,
            now=now,
        )
        draft = TaxonomyVersion.first_draft(
            id=uuid4(),
            taxonomy_id=taxonomy.id,
            now=now,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await ensure_content_owner(self._membership, command.actor, Owner.of(taxonomy))
        async with self._persistence.writing() as repos:
            await repos.taxonomies.add(taxonomy)
            await repos.versions.add(draft)
        return CreatedTaxonomy(taxonomy=taxonomy, draft=draft.summary())


@dataclass(frozen=True, slots=True)
class OpenDraft:
    """`copy_from_version`: the version whose tree the draft copies; None: the active one."""

    actor: str
    taxonomy_id: UUID
    copy_from_version: int | None = None
    label: str | None = None
    actor_display_name: str | None = None


class OpenDraftHandler:
    """Opens the next draft with a deep copy (new term ids) of a version's tree: the given
    version, else the active one (none active: the version must be given). Refused while a
    version is open, naming it. The taxonomy is locked first, so concurrent openings
    queue."""

    def __init__(
        self, taxonomies: TaxonomyRepository, versions: TaxonomyVersionRepository, clock: Clock
    ) -> None:
        self._taxonomies = taxonomies
        self._versions = versions
        self._clock = clock

    async def __call__(self, command: OpenDraft) -> VersionContent:
        taxonomy = await existing_taxonomy(self._taxonomies, command.taxonomy_id)
        existing = await self._versions.summaries(taxonomy.id)
        TaxonomyVersion.ensure_none_open(existing)
        source = await self._source(taxonomy, command.copy_from_version)
        draft = TaxonomyVersion.next_draft(
            id=uuid4(),
            taxonomy_id=command.taxonomy_id,
            existing=existing,
            now=self._clock.now(),
            label=command.label,
            copy_of=source,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await self._versions.add(draft)
        return content_of(draft)

    async def _source(self, taxonomy: Taxonomy, number: int | None) -> TaxonomyVersion:
        if number is not None:
            return await existing_version(self._versions, taxonomy.id, number)
        active = (
            await self._versions.get_by_id(taxonomy.active_version_id)
            if taxonomy.active_version_id is not None
            else None
        )
        if active is None:
            raise NoActiveVersionToCopy(taxonomy.id)
        return active


@dataclass(frozen=True, slots=True)
class UpdateTaxonomy:
    """Only what is given changes; `slug=None` clears the slug."""

    actor: str
    taxonomy_id: UUID
    slug: str | Unset | None = UNSET
    name: str | Unset = UNSET
    description: str | Unset = UNSET
    countries: frozenset[str] | Unset = UNSET
    content_owner_team_id: UUID | Unset = UNSET
    required_signatures: int | Unset = UNSET


class UpdateTaxonomyHandler:
    """The caller must cover the CURRENT content owner team (asked from a read, before the
    write; the write re-checks that the owner did not change meanwhile). The team and
    countries cannot change while a version is in validation (its stage holds their
    snapshot)."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: UpdateTaxonomy) -> Taxonomy:
        async with self._persistence.reading() as repos:
            owner = Owner.of(await existing_taxonomy(repos.taxonomies, command.taxonomy_id))
        await ensure_content_owner(self._membership, command.actor, owner)
        async with self._persistence.writing() as repos:
            taxonomy = await existing_taxonomy(repos.taxonomies, command.taxonomy_id)
            owner.ensure_still(taxonomy)
            summaries = await repos.versions.summaries(taxonomy.id)
            taxonomy.revise(
                now=self._clock.now(),
                validation_in_progress=any(
                    s.status is VersionStatus.IN_VALIDATION for s in summaries
                ),
                slug=command.slug,
                name=command.name,
                description=command.description,
                countries=command.countries,
                content_owner_team_id=command.content_owner_team_id,
                required_signatures=command.required_signatures,
            )
            await repos.taxonomies.save(taxonomy)
        return taxonomy
