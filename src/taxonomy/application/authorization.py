"""Coverage checks for governance. Membership may be a slow HTTP call, so a handler reads
what to check (a read-only snapshot), asks membership with NO transaction open, and only
then opens the write, where it re-checks that the owner it checked is still the one."""

from collections.abc import Set
from dataclasses import dataclass
from uuid import UUID

from taxonomy.application.errors import ConcurrentChange, NotAuthorized
from taxonomy.application.ports.membership import Membership
from taxonomy.domain.model.taxonomy import Taxonomy


@dataclass(frozen=True, slots=True)
class Owner:
    """The team and countries a coverage check was made against."""

    team_id: UUID
    countries: frozenset[str]

    @classmethod
    def of(cls, taxonomy: Taxonomy) -> "Owner":
        return cls(team_id=taxonomy.content_owner_team_id, countries=taxonomy.countries)

    def ensure_still(self, taxonomy: Taxonomy) -> None:
        if Owner.of(taxonomy) != self:
            raise ConcurrentChange()


async def ensure_covers(
    membership: Membership, oid: str, team_id: UUID, countries: Set[str]
) -> None:
    if not await membership.covers(oid, team_id, countries):
        raise NotAuthorized(oid)


async def ensure_content_owner(membership: Membership, oid: str, owner: Owner) -> None:
    """The caller covers the taxonomy's content owner team for its countries."""
    await ensure_covers(membership, oid, owner.team_id, owner.countries)
