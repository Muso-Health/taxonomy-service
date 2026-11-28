"""Repository ports, owned by the domain. Adapters translate the store's own uniqueness
guarantees into the domain's conflicts (SlugAlreadyUsed, DuplicateVersion,
VersionAlreadyOpen, DuplicateTermCode): a raw integrity error never escapes."""

from typing import Protocol
from uuid import UUID

from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.version import TaxonomyVersion, VersionSummary


class TaxonomyRepository(Protocol):
    async def add(self, taxonomy: Taxonomy) -> None: ...

    async def get(self, taxonomy_id: UUID) -> Taxonomy | None: ...

    async def save(self, taxonomy: Taxonomy) -> None:
        """Stores the taxonomy's current metadata, countries and active version."""
        ...

    async def list(self, *, country: str | None = None, slug: str | None = None) -> list[Taxonomy]:
        """By name then id. `country`: the taxonomies applying to it, those for every
        country included."""
        ...


class TaxonomyVersionRepository(Protocol):
    async def add(self, version: TaxonomyVersion) -> None: ...

    async def get(self, taxonomy_id: UUID, version: int) -> TaxonomyVersion | None: ...

    async def get_by_id(self, version_id: UUID) -> TaxonomyVersion | None: ...

    async def summaries(self, taxonomy_id: UUID) -> list[VersionSummary]:
        """Every version of the taxonomy, by number."""
        ...

    async def save(self, version: TaxonomyVersion) -> None:
        """Stores the version's status and its current term tree."""
        ...
