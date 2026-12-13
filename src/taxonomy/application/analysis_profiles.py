"""Use cases on analysis profiles and the references of their drafts. The writes on an
existing profile run through AsAnalysisProfileOwner, which gives them the locked profile.
References are checked for their shape only here; their coherence (validated versions, the
prompt's placeholder) and the digest come at submit (analysis_profile_governance)."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.analysis_profile_authorization import (
    covers_team,
    ensure_analysis_profile_owner,
    existing_analysis_profile,
    existing_analysis_profile_version,
)
from taxonomy.application.analysis_profile_coherence import (
    ResolvedProfileContent,
    resolve_profile_content,
)
from taxonomy.application.errors import (
    AnalysisProfileVersionNotFound,
    NoActiveAnalysisProfileVersion,
    NoActiveAnalysisProfileVersionToCopy,
)
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import (
    AnalysisProfileVersion,
    AnalysisProfileVersionSummary,
    ProfileReferences,
)


@dataclass(frozen=True, slots=True)
class CreateAnalysisProfile:
    """`references`: None, to be set later."""

    actor: str
    key: str
    name: str
    description: str
    content_owner_team_id: UUID
    references: ProfileReferences | None = None
    actor_display_name: str | None = None


@dataclass(frozen=True, slots=True)
class CreatedAnalysisProfile:
    analysis_profile: AnalysisProfile
    draft: AnalysisProfileVersionSummary


class CreateAnalysisProfileHandler:
    """Creates the analysis profile and its first draft (version 1), authored by the
    caller, who must cover the content owner team they assign (asked with no transaction open;
    403 otherwise, nothing created). The input is validated before membership is asked."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: CreateAnalysisProfile) -> CreatedAnalysisProfile:
        now = self._clock.now()
        aggregate = AnalysisProfile.create(
            id=uuid4(),
            key=command.key,
            name=command.name,
            description=command.description,
            content_owner_team_id=command.content_owner_team_id,
            now=now,
        )
        draft = AnalysisProfileVersion.first_draft(
            id=uuid4(),
            analysis_profile_id=aggregate.id,
            now=now,
            references=command.references,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await ensure_analysis_profile_owner(
            self._membership, command.actor, aggregate.content_owner_team_id
        )
        async with self._persistence.writing() as repos:
            await repos.analysis_profiles.add(aggregate)
            await repos.analysis_profile_versions.add(draft)
        return CreatedAnalysisProfile(analysis_profile=aggregate, draft=draft.summary())


@dataclass(frozen=True, slots=True)
class OpenAnalysisProfileDraft:
    """`copy_from_version`: the version whose references the draft copies; None: the active
    one."""

    actor: str
    key: str
    copy_from_version: int | None = None
    label: str | None = None
    actor_display_name: str | None = None


class OpenAnalysisProfileDraftWrite:
    """Opens the next draft with a version's references: the given version, else the active one.
    Refused while a version is open, naming it."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self, repos: Repositories, aggregate: AnalysisProfile, command: OpenAnalysisProfileDraft
    ) -> AnalysisProfileVersionSummary:
        existing = await repos.analysis_profile_versions.summaries(aggregate.id)
        AnalysisProfileVersion.ensure_none_open(existing)
        draft = AnalysisProfileVersion.next_draft(
            id=uuid4(),
            analysis_profile_id=aggregate.id,
            existing=existing,
            now=self._clock.now(),
            copy_of=await self._source(repos, aggregate, command.copy_from_version),
            label=command.label,
            author_oid=command.actor,
            author_display_name=command.actor_display_name,
        )
        await repos.analysis_profile_versions.add(draft)
        return draft.summary()

    async def _source(
        self, repos: Repositories, aggregate: AnalysisProfile, number: int | None
    ) -> AnalysisProfileVersion:
        if number is not None:
            return await existing_analysis_profile_version(
                repos.analysis_profile_versions, aggregate, number
            )
        active = (
            await repos.analysis_profile_versions.get_by_id(aggregate.active_version_id)
            if aggregate.active_version_id is not None
            else None
        )
        if active is None:
            raise NoActiveAnalysisProfileVersionToCopy(aggregate.key)
        return active


@dataclass(frozen=True, slots=True)
class SetAnalysisProfileReferences:
    actor: str
    key: str
    version: int
    references: ProfileReferences


async def set_analysis_profile_references(
    repos: Repositories, aggregate: AnalysisProfile, command: SetAnalysisProfileReferences
) -> AnalysisProfileVersionSummary:
    version = await existing_analysis_profile_version(
        repos.analysis_profile_versions, aggregate, command.version
    )
    version.set_references(command.references)
    await repos.analysis_profile_versions.save(version)
    return version.summary()


@dataclass(frozen=True, slots=True)
class GetAnalysisProfileDetail:
    actor: str
    key: str


@dataclass(frozen=True, slots=True)
class AnalysisProfileDetail:
    analysis_profile: AnalysisProfile
    versions: tuple[AnalysisProfileVersionSummary, ...]
    can_edit: bool

    @property
    def active_version(self) -> int | None:
        active = self.analysis_profile.active_version_id
        return next((v.version for v in self.versions if v.id == active), None)


class AnalysisProfileDetailReader:
    """An analysis profile with its versions, and whether the caller may edit it."""

    def __init__(self, persistence: Persistence, membership: Membership) -> None:
        self._persistence = persistence
        self._membership = membership

    async def __call__(self, request: GetAnalysisProfileDetail) -> AnalysisProfileDetail:
        async with self._persistence.reading() as repos:
            aggregate = await existing_analysis_profile(repos.analysis_profiles, request.key)
            versions = await repos.analysis_profile_versions.summaries(aggregate.id)
        can_edit = await covers_team(
            self._membership, request.actor, aggregate.content_owner_team_id
        )
        return AnalysisProfileDetail(
            analysis_profile=aggregate, versions=tuple(versions), can_edit=can_edit
        )


@dataclass(frozen=True, slots=True)
class ResolveAnalysisProfile:
    """`version`: a version number, or None for the active version."""

    key: str
    version: int | None = None


@dataclass(frozen=True, slots=True)
class ResolvedAnalysisProfile:
    """A validated profile version with its three pieces resolved: everything a consumer
    runs with, in one read."""

    analysis_profile: AnalysisProfile
    version: AnalysisProfileVersionSummary
    content: ResolvedProfileContent


class ResolveAnalysisProfileReader:
    """A profile with one of its versions (by number, or the active one) and the content its
    references resolve to, for backend consumers, who only ever consume validated content: a
    version not validated is not found, exactly like a missing one. A deprecated version is
    still read by number."""

    def __init__(self, repos: Repositories) -> None:
        self._repos = repos

    async def __call__(self, request: ResolveAnalysisProfile) -> ResolvedAnalysisProfile:
        aggregate = await existing_analysis_profile(self._repos.analysis_profiles, request.key)
        versions = self._repos.analysis_profile_versions
        if request.version is None:
            version = (
                await versions.get_by_id(aggregate.active_version_id)
                if aggregate.active_version_id is not None
                else None
            )
            if version is None:
                raise NoActiveAnalysisProfileVersion(aggregate.key)
        else:
            version = await existing_analysis_profile_version(versions, aggregate, request.version)
            if not version.is_validated:
                raise AnalysisProfileVersionNotFound(aggregate.key, request.version)
        assert version.references is not None  # validated: references set
        content = await resolve_profile_content(self._repos, version.references)
        return ResolvedAnalysisProfile(
            analysis_profile=aggregate, version=version.summary(), content=content
        )
