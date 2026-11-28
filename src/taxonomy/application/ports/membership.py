from collections.abc import Set
from typing import Protocol
from uuid import UUID


class Membership(Protocol):
    """Team membership, owned by the data catalog. This service only asks; the rule deciding
    whether a member's countries overlap the taxonomy's lives on the catalog's side."""

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        """Whether the user covers the team for these taxonomy countries (empty: every
        country). Only a real answer is a boolean: an unknown team raises TeamNotInCatalog,
        any other failure a MembershipError; never a silent False."""
        ...
