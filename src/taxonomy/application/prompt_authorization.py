"""Coverage checks for prompts, as for taxonomies (see authorization): membership is asked
with no transaction open, then the write re-checks the owner. A prompt is global: its content
owner team must be covered for every country (an empty set of countries)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from taxonomy.application.errors import (
    PromptConcurrentChange,
    PromptNotAuthorized,
    PromptNotFound,
    PromptVersionNotFound,
)
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptVersion
from taxonomy.domain.repositories import PromptRepository, PromptVersionRepository

EVERY_COUNTRY: frozenset[str] = frozenset()


async def existing_prompt(prompts: PromptRepository, key: str) -> Prompt:
    found = await prompts.get(key)
    if found is None:
        raise PromptNotFound(key)
    return found


async def existing_prompt_version(
    versions: PromptVersionRepository, prompt: Prompt, version: int
) -> PromptVersion:
    found = await versions.get(prompt.id, version)
    if found is None:
        raise PromptVersionNotFound(prompt.key, version)
    return found


async def covers_team(membership: Membership, oid: str, team_id: UUID) -> bool:
    return await membership.covers(oid, team_id, EVERY_COUNTRY)


async def ensure_prompt_owner(membership: Membership, oid: str, team_id: UUID) -> None:
    """The caller covers the content owner team for every country."""
    if not await covers_team(membership, oid, team_id):
        raise PromptNotAuthorized(oid)


def ensure_still_owned_by(prompt: Prompt, team_id: UUID) -> None:
    if prompt.content_owner_team_id != team_id:
        raise PromptConcurrentChange()


class OnPrompt(Protocol):
    """A command by a caller on one prompt."""

    @property
    def actor(self) -> str: ...

    @property
    def key(self) -> str: ...


type PromptWrite[C, R] = Callable[[Repositories, Prompt, C], Awaitable[R]]


@dataclass(frozen=True, slots=True)
class AsPromptOwner[C: OnPrompt, R]:
    """Runs a write only for a caller covering the prompt's content owner team: the owner is
    read, the caller checked with no transaction open (403 otherwise, nothing written), then
    the write runs on the locked prompt, its owner re-checked."""

    persistence: Persistence
    membership: Membership
    write: PromptWrite[C, R]

    async def __call__(self, command: C) -> R:
        async with self.persistence.reading() as repos:
            team_id = (await existing_prompt(repos.prompts, command.key)).content_owner_team_id
        await ensure_prompt_owner(self.membership, command.actor, team_id)
        async with self.persistence.writing() as repos:
            prompt = await existing_prompt(repos.prompts, command.key)
            ensure_still_owned_by(prompt, team_id)
            return await self.write(repos, prompt, command)
