"""Coverage checks for analysis profiles, as for prompts (see prompt_authorization):
membership is asked with no transaction open, then the write re-checks the owner. A profile
is global: its content owner team must be covered for every country (an empty set of
countries)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from taxonomy.application.errors import (
    AnalysisProfileConcurrentChange,
    AnalysisProfileNotAuthorized,
    AnalysisProfileNotFound,
    AnalysisProfileVersionNotFound,
)
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import AnalysisProfileVersion
from taxonomy.domain.repositories import AnalysisProfileRepository, AnalysisProfileVersionRepository

EVERY_COUNTRY: frozenset[str] = frozenset()


async def existing_analysis_profile(
    analysis_profile: AnalysisProfileRepository, key: str
) -> AnalysisProfile:
    found = await analysis_profile.get(key)
    if found is None:
        raise AnalysisProfileNotFound(key)
    return found


async def existing_analysis_profile_version(
    versions: AnalysisProfileVersionRepository, aggregate: AnalysisProfile, version: int
) -> AnalysisProfileVersion:
    found = await versions.get(aggregate.id, version)
    if found is None:
        raise AnalysisProfileVersionNotFound(aggregate.key, version)
    return found


async def covers_team(membership: Membership, oid: str, team_id: UUID) -> bool:
    return await membership.covers(oid, team_id, EVERY_COUNTRY)


async def ensure_analysis_profile_owner(membership: Membership, oid: str, team_id: UUID) -> None:
    """The caller covers the content owner team for every country."""
    if not await covers_team(membership, oid, team_id):
        raise AnalysisProfileNotAuthorized(oid)


def ensure_still_owned_by(aggregate: AnalysisProfile, team_id: UUID) -> None:
    if aggregate.content_owner_team_id != team_id:
        raise AnalysisProfileConcurrentChange()


class OnAnalysisProfile(Protocol):
    """A command by a caller on one analysis profile."""

    @property
    def actor(self) -> str: ...

    @property
    def key(self) -> str: ...


type AnalysisProfileWrite[C, R] = Callable[[Repositories, AnalysisProfile, C], Awaitable[R]]


@dataclass(frozen=True, slots=True)
class AsAnalysisProfileOwner[C: OnAnalysisProfile, R]:
    """Runs a write only for a caller covering the resource's content owner team: the owner is
    read, the caller checked with no transaction open (403 otherwise, nothing written), then
    the write runs on the locked resource, its owner re-checked."""

    persistence: Persistence
    membership: Membership
    write: AnalysisProfileWrite[C, R]

    async def __call__(self, command: C) -> R:
        async with self.persistence.reading() as repos:
            found = await existing_analysis_profile(repos.analysis_profiles, command.key)
            team_id = found.content_owner_team_id
        await ensure_analysis_profile_owner(self.membership, command.actor, team_id)
        async with self.persistence.writing() as repos:
            aggregate = await existing_analysis_profile(repos.analysis_profiles, command.key)
            ensure_still_owned_by(aggregate, team_id)
            return await self.write(repos, aggregate, command)
