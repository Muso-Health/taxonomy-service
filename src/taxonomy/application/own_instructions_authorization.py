"""Coverage checks for own instructions, as for prompts (see prompt_authorization):
membership is asked with no transaction open, then the write re-checks the owner. Own
instructions are global: their content owner team must be covered for every country (an empty
set of countries)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from taxonomy.application.errors import (
    OwnInstructionsConcurrentChange,
    OwnInstructionsNotAuthorized,
    OwnInstructionsNotFound,
    OwnInstructionsVersionNotFound,
)
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import OwnInstructionsVersion
from taxonomy.domain.repositories import OwnInstructionsRepository, OwnInstructionsVersionRepository

EVERY_COUNTRY: frozenset[str] = frozenset()


async def existing_own_instructions(
    own_instructions: OwnInstructionsRepository, key: str
) -> OwnInstructions:
    found = await own_instructions.get(key)
    if found is None:
        raise OwnInstructionsNotFound(key)
    return found


async def existing_own_instructions_version(
    versions: OwnInstructionsVersionRepository, aggregate: OwnInstructions, version: int
) -> OwnInstructionsVersion:
    found = await versions.get(aggregate.id, version)
    if found is None:
        raise OwnInstructionsVersionNotFound(aggregate.key, version)
    return found


async def covers_team(membership: Membership, oid: str, team_id: UUID) -> bool:
    return await membership.covers(oid, team_id, EVERY_COUNTRY)


async def ensure_own_instructions_owner(membership: Membership, oid: str, team_id: UUID) -> None:
    """The caller covers the content owner team for every country."""
    if not await covers_team(membership, oid, team_id):
        raise OwnInstructionsNotAuthorized(oid)


def ensure_still_owned_by(aggregate: OwnInstructions, team_id: UUID) -> None:
    if aggregate.content_owner_team_id != team_id:
        raise OwnInstructionsConcurrentChange()


class OnOwnInstructions(Protocol):
    """A command by a caller on one own instructions resource."""

    @property
    def actor(self) -> str: ...

    @property
    def key(self) -> str: ...


type OwnInstructionsWrite[C, R] = Callable[[Repositories, OwnInstructions, C], Awaitable[R]]


@dataclass(frozen=True, slots=True)
class AsOwnInstructionsOwner[C: OnOwnInstructions, R]:
    """Runs a write only for a caller covering the resource's content owner team: the owner is
    read, the caller checked with no transaction open (403 otherwise, nothing written), then
    the write runs on the locked resource, its owner re-checked."""

    persistence: Persistence
    membership: Membership
    write: OwnInstructionsWrite[C, R]

    async def __call__(self, command: C) -> R:
        async with self.persistence.reading() as repos:
            found = await existing_own_instructions(repos.own_instructions, command.key)
            team_id = found.content_owner_team_id
        await ensure_own_instructions_owner(self.membership, command.actor, team_id)
        async with self.persistence.writing() as repos:
            aggregate = await existing_own_instructions(repos.own_instructions, command.key)
            ensure_still_owned_by(aggregate, team_id)
            return await self.write(repos, aggregate, command)
