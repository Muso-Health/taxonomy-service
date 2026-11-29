"""Coverage checks for governance. Membership may be a slow HTTP call, so a handler reads
what to check (a read-only snapshot), asks membership with NO transaction open, and only
then opens the write, where it re-checks that the owner it checked is still the one."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from taxonomy.application.errors import ConcurrentChange, NotAuthorized
from taxonomy.application.lookups import existing_taxonomy
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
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


async def covers_content_owner(membership: Membership, oid: str, owner: Owner) -> bool:
    """Whether the caller covers the taxonomy's content owner team for its countries."""
    return await membership.covers(oid, owner.team_id, owner.countries)


async def ensure_content_owner(membership: Membership, oid: str, owner: Owner) -> None:
    """The caller covers the taxonomy's content owner team for its countries."""
    if not await covers_content_owner(membership, oid, owner):
        raise NotAuthorized(oid)


class OnTaxonomy(Protocol):
    """A command by a caller on one taxonomy."""

    @property
    def actor(self) -> str: ...

    @property
    def taxonomy_id(self) -> UUID: ...


type WriteUseCase[C, R] = Callable[[Repositories], Callable[[C], Awaitable[R]]]


class AsContentOwner[C: OnTaxonomy, R]:
    """Runs an editing use case (opening a draft, changing its terms) only for a caller
    covering the taxonomy's content owner team for its countries: the owner is read, the
    caller checked with no transaction open (403 otherwise, nothing written), then the use
    case runs in a write that re-checks the owner did not change meanwhile."""

    def __init__(
        self, persistence: Persistence, membership: Membership, write: WriteUseCase[C, R]
    ) -> None:
        self._persistence = persistence
        self._membership = membership
        self._write = write

    async def __call__(self, command: C) -> R:
        async with self._persistence.reading() as repos:
            owner = Owner.of(await existing_taxonomy(repos.taxonomies, command.taxonomy_id))
        await ensure_content_owner(self._membership, command.actor, owner)
        async with self._persistence.writing() as repos:
            owner.ensure_still(await existing_taxonomy(repos.taxonomies, command.taxonomy_id))
            return await self._write(repos)(command)


@dataclass(frozen=True, slots=True)
class TaxonomyDetail:
    taxonomy: Taxonomy
    can_edit: bool


@dataclass(frozen=True, slots=True)
class GetTaxonomyDetail:
    actor: str
    taxonomy_id: UUID


class TaxonomyDetailReader:
    """A taxonomy and whether the caller may edit it (the editing coverage check)."""

    def __init__(self, persistence: Persistence, membership: Membership) -> None:
        self._persistence = persistence
        self._membership = membership

    async def __call__(self, request: GetTaxonomyDetail) -> TaxonomyDetail:
        async with self._persistence.reading() as repos:
            taxonomy = await existing_taxonomy(repos.taxonomies, request.taxonomy_id)
        can_edit = await covers_content_owner(self._membership, request.actor, Owner.of(taxonomy))
        return TaxonomyDetail(taxonomy=taxonomy, can_edit=can_edit)
