"""An in-memory membership for tests and local development. Its overlap rule is a stand-in
for the catalog's: a grant for every country covers anything; a grant for some countries
covers a taxonomy sharing at least one of them (not an every-country taxonomy)."""

from collections.abc import Iterable, Set
from uuid import UUID


class InMemoryMembership:
    def __init__(self) -> None:
        # (oid, team) -> the granted countries; None: every country.
        self._grants: dict[tuple[str, UUID], frozenset[str] | None] = {}
        self._everywhere: set[str] = set()

    def grant_every_team(self, oid: str) -> None:
        """Every team, every country (the local dev personas)."""
        self._everywhere.add(oid)

    def grant(self, oid: str, team_id: UUID, countries: Iterable[str] | None = None) -> None:
        self._grants[(oid, team_id)] = frozenset(countries) if countries is not None else None

    def revoke(self, oid: str, team_id: UUID) -> None:
        self._grants.pop((oid, team_id), None)

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        if oid in self._everywhere:
            return True
        key = (oid, team_id)
        if key not in self._grants:
            return False
        granted = self._grants[key]
        if granted is None:
            return True
        return bool(countries) and not granted.isdisjoint(countries)
