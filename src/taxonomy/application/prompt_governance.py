"""Prompt validation (submit, sign, read), the active-version pointer and deprecation, under
the taxonomies' rules: membership is asked before the write, and the prompt is locked first."""

from dataclasses import dataclass
from uuid import uuid4

from taxonomy.application.errors import NoValidation
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.application.prompt_authorization import (
    covers_team,
    ensure_prompt_owner,
    ensure_still_owned_by,
    existing_prompt,
    existing_prompt_version,
)
from taxonomy.domain.errors import PromptSignerNotCovering
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import (
    PromptValidationStage,
    PromptVersion,
    PromptVersionSummary,
)
from taxonomy.domain.repositories import PromptRepository, PromptVersionRepository


@dataclass(frozen=True, slots=True)
class PromptValidationView:
    key: str
    version: PromptVersionSummary
    stage: PromptValidationStage


def _view(
    prompt: Prompt, version: PromptVersion, stage: PromptValidationStage
) -> PromptValidationView:
    return PromptValidationView(key=prompt.key, version=version.summary(), stage=stage)


@dataclass(frozen=True, slots=True)
class SubmitPromptVersion:
    actor: str
    key: str
    version: int


class SubmitPromptVersionHandler:
    """The caller must cover the content owner team. The draft's author signs at once when
    covering it, under the name recorded when the draft was opened. Both are asked from a
    read, before the write; the write re-checks the owner and (in the domain) the draft."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SubmitPromptVersion) -> PromptValidationView:
        async with self._persistence.reading() as repos:
            prompt = await existing_prompt(repos.prompts, command.key)
            version = await existing_prompt_version(repos.prompt_versions, prompt, command.version)
        team_id = prompt.content_owner_team_id
        await ensure_prompt_owner(self._membership, command.actor, team_id)
        author = version.author_oid
        author_covers = (
            author is not None
            and version.is_editable
            and await covers_team(self._membership, author, team_id)
        )
        async with self._persistence.writing() as repos:
            prompt = await existing_prompt(repos.prompts, command.key)
            ensure_still_owned_by(prompt, team_id)
            version = await existing_prompt_version(repos.prompt_versions, prompt, command.version)
            stage = version.submit(
                stage_id=uuid4(),
                prompt=prompt,
                now=self._clock.now(),
                author_covers=author_covers,
            )
            await repos.prompt_versions.save(version)
        return _view(prompt, version, stage)


@dataclass(frozen=True, slots=True)
class SignPromptVersion:
    actor: str
    key: str
    version: int
    actor_display_name: str | None = None


class SignPromptVersionHandler:
    """The caller signs the open stage: the version is in validation (from a read), the
    caller covers the stage's SNAPSHOT team (asked with no transaction open), then the write
    re-checks the status and records the signature (one per user)."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SignPromptVersion) -> PromptValidationView:
        async with self._persistence.reading() as repos:
            prompt = await existing_prompt(repos.prompts, command.key)
            version = await existing_prompt_version(repos.prompt_versions, prompt, command.version)
        stage = version.ensure_signable()
        if not await covers_team(self._membership, command.actor, stage.team_id):
            raise PromptSignerNotCovering(command.actor)
        async with self._persistence.writing() as repos:
            prompt = await existing_prompt(repos.prompts, command.key)
            version = await existing_prompt_version(repos.prompt_versions, prompt, command.version)
            # A version has one stage for good: still in validation means the same snapshot.
            stage = version.sign(
                signer_oid=command.actor,
                now=self._clock.now(),
                covers=True,
                signer_display_name=command.actor_display_name,
            )
            await repos.prompt_versions.save(version)
        return _view(prompt, version, stage)


@dataclass(frozen=True, slots=True)
class GetPromptValidation:
    key: str
    version: int


class GetPromptValidationReader:
    """A version's validation stage and signatures; a version never submitted has none."""

    def __init__(self, prompts: PromptRepository, versions: PromptVersionRepository) -> None:
        self._prompts = prompts
        self._versions = versions

    async def __call__(self, request: GetPromptValidation) -> PromptValidationView:
        prompt = await existing_prompt(self._prompts, request.key)
        version = await existing_prompt_version(self._versions, prompt, request.version)
        if version.validation is None:
            raise NoValidation(version.version)
        return _view(prompt, version, version.validation)


@dataclass(frozen=True, slots=True)
class SetActivePromptVersion:
    """`version=None` clears the active version."""

    actor: str
    key: str
    version: int | None


class SetActivePromptVersionWrite:
    """Promotes or rolls back (any validated, not deprecated version), or clears."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self, repos: Repositories, prompt: Prompt, command: SetActivePromptVersion
    ) -> Prompt:
        target = (
            await existing_prompt_version(repos.prompt_versions, prompt, command.version)
            if command.version is not None
            else None
        )
        prompt.set_active(target, now=self._clock.now())
        await repos.prompts.save(prompt)
        return prompt


@dataclass(frozen=True, slots=True)
class DeprecatePromptVersion:
    actor: str
    key: str
    version: int


class DeprecatePromptVersionWrite:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self, repos: Repositories, prompt: Prompt, command: DeprecatePromptVersion
    ) -> PromptVersionSummary:
        version = await existing_prompt_version(repos.prompt_versions, prompt, command.version)
        version.deprecate(now=self._clock.now(), active_version_id=prompt.active_version_id)
        await repos.prompt_versions.save(version)
        return version.summary()
