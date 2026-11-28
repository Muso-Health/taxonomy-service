"""Shared steps: find what a request names, or raise the application's not-found error."""

from uuid import UUID

from taxonomy.application.errors import TaxonomyNotFound, VersionNotFound
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.version import TaxonomyVersion
from taxonomy.domain.repositories import TaxonomyRepository, TaxonomyVersionRepository


async def existing_taxonomy(taxonomies: TaxonomyRepository, taxonomy_id: UUID) -> Taxonomy:
    found = await taxonomies.get(taxonomy_id)
    if found is None:
        raise TaxonomyNotFound(taxonomy_id)
    return found


async def existing_version(
    versions: TaxonomyVersionRepository, taxonomy_id: UUID, version: int
) -> TaxonomyVersion:
    found = await versions.get(taxonomy_id, version)
    if found is None:
        raise VersionNotFound(taxonomy_id, version)
    return found
