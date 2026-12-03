"""Use cases on prompts and the bodies of their drafts. The writes on an existing prompt run
through AsPromptOwner, which gives them the locked prompt."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.errors import (
    NoActivePromptVersion,
    NoActivePromptVersionToCopy,
    PromptVersionNotFound,
)
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.application.prompt_authorization import (
    covers_team,
    ensure_prompt_owner,
    existing_prompt,
    existing_prompt_version,
)
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptVersion, PromptVersionSummary
from taxonomy.domain.repositories import PromptRepository, PromptVersionRepository


@dataclass(frozen=True, slots=True)
class CreatePrompt:
    """`body`: None, to be written later."""

    actor: str
    key: str
    name: str
    description: str
    content_owner_team_id: UUID
    body: str | None = None
    actor_display_name: str | None = None


@dataclass(frozen=True, slots=True)
class CreatedPrompt:
    prompt: Prompt
    draft: PromptVersionSummary


class CreatePromptHandler:
    """Creates the prompt and its first draft (version 1), authored by the caller, who must
    cover the content owner team they assign (asked with no transaction open; 403 otherwise,
    nothing created). The input is validated before membership is asked."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: CreatePrompt) -> CreatedPrompt:
        now = self._clock.now()
        prompt = Prompt.create(
            id=uuid4(),
            key=command.key,
            name=command.name,
            description=command.description,
            content_owner_team_id=command.content_owner_team_id,
            now=now,
        )
        draft = PromptVersion.first_draft(
            id=uuid4(),
            prompt_id=prompt.id,
            now=now,
            body=command.body,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await ensure_prompt_owner(self._membership, command.actor, prompt.content_owner_team_id)
        async with self._persistence.writing() as repos:
            await repos.prompts.add(prompt)
            await repos.prompt_versions.add(draft)
        return CreatedPrompt(prompt=prompt, draft=draft.summary())


@dataclass(frozen=True, slots=True)
class OpenPromptDraft:
    """`copy_from_version`: the version whose body the draft copies; None: the active one."""

    actor: str
    key: str
    copy_from_version: int | None = None
    label: str | None = None
    actor_display_name: str | None = None


class OpenPromptDraftWrite:
    """Opens the next draft with a version's body: the given version, else the active one.
    Refused while a version is open, naming it."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self, repos: Repositories, prompt: Prompt, command: OpenPromptDraft
    ) -> PromptVersionSummary:
        existing = await repos.prompt_versions.summaries(prompt.id)
        PromptVersion.ensure_none_open(existing)
        draft = PromptVersion.next_draft(
            id=uuid4(),
            prompt_id=prompt.id,
            existing=existing,
            now=self._clock.now(),
            copy_of=await self._source(repos, prompt, command.copy_from_version),
            label=command.label,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await repos.prompt_versions.add(draft)
        return draft.summary()

    async def _source(
        self, repos: Repositories, prompt: Prompt, number: int | None
    ) -> PromptVersion:
        if number is not None:
            return await existing_prompt_version(repos.prompt_versions, prompt, number)
        active = (
            await repos.prompt_versions.get_by_id(prompt.active_version_id)
            if prompt.active_version_id is not None
            else None
        )
        if active is None:
            raise NoActivePromptVersionToCopy(prompt.key)
        return active


@dataclass(frozen=True, slots=True)
class EditPromptBody:
    actor: str
    key: str
    version: int
    body: str


async def edit_prompt_body(
    repos: Repositories, prompt: Prompt, command: EditPromptBody
) -> PromptVersionSummary:
    version = await existing_prompt_version(repos.prompt_versions, prompt, command.version)
    version.edit_body(command.body)
    await repos.prompt_versions.save(version)
    return version.summary()


@dataclass(frozen=True, slots=True)
class GetPromptDetail:
    actor: str
    key: str


@dataclass(frozen=True, slots=True)
class PromptDetail:
    prompt: Prompt
    versions: tuple[PromptVersionSummary, ...]
    can_edit: bool

    @property
    def active_version(self) -> int | None:
        active = self.prompt.active_version_id
        return next((v.version for v in self.versions if v.id == active), None)


class PromptDetailReader:
    """A prompt with its versions, and whether the caller may edit it."""

    def __init__(self, persistence: Persistence, membership: Membership) -> None:
        self._persistence = persistence
        self._membership = membership

    async def __call__(self, request: GetPromptDetail) -> PromptDetail:
        async with self._persistence.reading() as repos:
            prompt = await existing_prompt(repos.prompts, request.key)
            versions = await repos.prompt_versions.summaries(prompt.id)
        can_edit = await covers_team(self._membership, request.actor, prompt.content_owner_team_id)
        return PromptDetail(prompt=prompt, versions=tuple(versions), can_edit=can_edit)


@dataclass(frozen=True, slots=True)
class ResolvePrompt:
    """`version`: a version number, or None for the active version."""

    key: str
    version: int | None = None


@dataclass(frozen=True, slots=True)
class ResolvedPrompt:
    prompt: Prompt
    version: PromptVersionSummary


class ResolvePromptReader:
    """A prompt with one of its versions (by number, or the active one), for backend
    consumers, who only ever consume validated content: a version not validated is not
    found, exactly like a missing one. A deprecated version is still read by number."""

    def __init__(self, prompts: PromptRepository, versions: PromptVersionRepository) -> None:
        self._prompts = prompts
        self._versions = versions

    async def __call__(self, request: ResolvePrompt) -> ResolvedPrompt:
        prompt = await existing_prompt(self._prompts, request.key)
        if request.version is None:
            version = (
                await self._versions.get_by_id(prompt.active_version_id)
                if prompt.active_version_id is not None
                else None
            )
            if version is None:
                raise NoActivePromptVersion(prompt.key)
        else:
            version = await existing_prompt_version(self._versions, prompt, request.version)
            if not version.is_validated:
                raise PromptVersionNotFound(prompt.key, request.version)
        return ResolvedPrompt(prompt=prompt, version=version.summary())
