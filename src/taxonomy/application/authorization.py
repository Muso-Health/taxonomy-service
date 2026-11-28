from collections.abc import Set
from uuid import UUID

from taxonomy.application.errors import NotAuthorized
from taxonomy.application.ports.membership import Membership
from taxonomy.domain.model.taxonomy import Taxonomy


async def ensure_covers(
    membership: Membership, oid: str, team_id: UUID, countries: Set[str]
) -> None:
    if not await membership.covers(oid, team_id, countries):
        raise NotAuthorized(oid)


async def ensure_content_owner(membership: Membership, oid: str, taxonomy: Taxonomy) -> None:
    """The caller covers the taxonomy's CURRENT content owner team for its countries."""
    await ensure_covers(membership, oid, taxonomy.content_owner_team_id, taxonomy.countries)
