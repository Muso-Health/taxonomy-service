"""Read use cases. Any authenticated caller may read (checked at the edge)."""

from dataclasses import dataclass
from uuid import UUID

from taxonomy.application.errors import NoActiveVersion, TaxonomySlugNotFound, VersionNotFound
from taxonomy.application.lookups import existing_taxonomy, existing_version
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, VersionSummary
from taxonomy.domain.repositories import TaxonomyRepository, TaxonomyVersionRepository


@dataclass(frozen=True, slots=True)
class TermNode:
    id: UUID
    parent_id: UUID | None
    code: str
    position: int
    fields: tuple[Field, ...]
    children: tuple["TermNode", ...]


@dataclass(frozen=True, slots=True)
class VersionContent:
    version: VersionSummary
    terms: tuple[TermNode, ...]


def content_of(version: TaxonomyVersion) -> VersionContent:
    def nodes(parent_id: UUID | None) -> tuple[TermNode, ...]:
        return tuple(
            TermNode(
                id=t.id,
                parent_id=t.parent_id,
                code=t.code,
                position=t.position,
                fields=t.fields,
                children=nodes(t.id),
            )
            for t in version.children_of(parent_id)
        )

    return VersionContent(version=version.summary(), terms=nodes(None))


@dataclass(frozen=True, slots=True)
class ListTaxonomies:
    country: str | None = None
    slug: str | None = None


@dataclass(frozen=True, slots=True)
class TaxonomyListing:
    """A listed taxonomy with every version's summary, by number."""

    taxonomy: Taxonomy
    versions: tuple[VersionSummary, ...]

    @property
    def active_version(self) -> int | None:
        active = self.taxonomy.active_version_id
        return next((v.version for v in self.versions if v.id == active), None)


class ListTaxonomiesReader:
    def __init__(self, taxonomies: TaxonomyRepository, versions: TaxonomyVersionRepository) -> None:
        self._taxonomies = taxonomies
        self._versions = versions

    async def __call__(self, request: ListTaxonomies) -> list[TaxonomyListing]:
        found = await self._taxonomies.list(country=request.country, slug=request.slug)
        return [
            TaxonomyListing(taxonomy=t, versions=tuple(await self._versions.summaries(t.id)))
            for t in found
        ]


class ListVersionsReader:
    def __init__(self, taxonomies: TaxonomyRepository, versions: TaxonomyVersionRepository) -> None:
        self._taxonomies = taxonomies
        self._versions = versions

    async def __call__(self, taxonomy_id: UUID) -> list[VersionSummary]:
        await existing_taxonomy(self._taxonomies, taxonomy_id)
        return await self._versions.summaries(taxonomy_id)


@dataclass(frozen=True, slots=True)
class GetVersion:
    taxonomy_id: UUID
    version: int


class GetVersionContentReader:
    def __init__(self, versions: TaxonomyVersionRepository) -> None:
        self._versions = versions

    async def __call__(self, request: GetVersion) -> VersionContent:
        version = await existing_version(self._versions, request.taxonomy_id, request.version)
        return content_of(version)


class GetActiveContentReader:
    def __init__(self, taxonomies: TaxonomyRepository, versions: TaxonomyVersionRepository) -> None:
        self._taxonomies = taxonomies
        self._versions = versions

    async def __call__(self, taxonomy_id: UUID) -> VersionContent:
        taxonomy = await existing_taxonomy(self._taxonomies, taxonomy_id)
        return content_of(await _active_version(self._versions, taxonomy))


async def _active_version(
    versions: TaxonomyVersionRepository, taxonomy: Taxonomy
) -> TaxonomyVersion:
    if taxonomy.active_version_id is None:
        raise NoActiveVersion(taxonomy.id)
    version = await versions.get_by_id(taxonomy.active_version_id)
    if version is None:
        raise NoActiveVersion(taxonomy.id)
    return version


@dataclass(frozen=True, slots=True)
class ResolveVersion:
    """`version`: a version number, or None for the active version."""

    taxonomy_id: UUID
    version: int | None = None


@dataclass(frozen=True, slots=True)
class ResolvedVersion:
    taxonomy: Taxonomy
    content: VersionContent


class ResolveVersionReader:
    """A taxonomy with one of its versions (by number, or the active one) and its tree, for
    backend consumers, who only ever consume validated content: a version not validated
    (a draft, one in validation) is not found, exactly like a missing one."""

    def __init__(self, taxonomies: TaxonomyRepository, versions: TaxonomyVersionRepository) -> None:
        self._taxonomies = taxonomies
        self._versions = versions

    async def __call__(self, request: ResolveVersion) -> ResolvedVersion:
        taxonomy = await existing_taxonomy(self._taxonomies, request.taxonomy_id)
        if request.version is None:
            version = await _active_version(self._versions, taxonomy)
        else:
            version = await existing_version(self._versions, taxonomy.id, request.version)
            if not version.is_validated:
                raise VersionNotFound(taxonomy.id, request.version)
        return ResolvedVersion(taxonomy=taxonomy, content=content_of(version))


@dataclass(frozen=True, slots=True)
class ResolveVersionBySlug:
    """`slug`: the taxonomy's stable handle across environments; `version`: a version number,
    or None for the active version."""

    slug: str
    version: int | None = None


class ResolveVersionBySlugReader:
    """`ResolveVersionReader`, the taxonomy found by its slug: the same validated-only rule."""

    def __init__(self, taxonomies: TaxonomyRepository, versions: TaxonomyVersionRepository) -> None:
        self._taxonomies = taxonomies
        self._resolve = ResolveVersionReader(taxonomies, versions)

    async def __call__(self, request: ResolveVersionBySlug) -> ResolvedVersion:
        found = await self._taxonomies.list(slug=request.slug)
        if not found:
            raise TaxonomySlugNotFound(request.slug)
        return await self._resolve(ResolveVersion(found[0].id, request.version))
