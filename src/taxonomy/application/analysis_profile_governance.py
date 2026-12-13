"""Analysis profile validation (submit, sign, read), the active-version pointer and
deprecation, under the prompts' rules: membership is asked before the write, and the profile
is locked first. At submit and at each signature, inside the write, the version's references
are resolved and checked (analysis_profile_coherence) and their content digested: the
signature completing the stage stores that digest. Any incoherence refuses the whole write."""

from dataclasses import dataclass
from uuid import uuid4

from taxonomy.application.analysis_profile_authorization import (
    covers_team,
    ensure_analysis_profile_owner,
    ensure_still_owned_by,
    existing_analysis_profile,
    existing_analysis_profile_version,
)
from taxonomy.application.analysis_profile_coherence import resolve_profile_content
from taxonomy.application.errors import NoValidation
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.domain.errors import (
    AnalysisProfileSignerNotCovering,
    InvalidProfileReferences,
    VersionNotSubmittable,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import (
    AnalysisProfileValidationStage,
    AnalysisProfileVersion,
    AnalysisProfileVersionSummary,
)
from taxonomy.domain.repositories import AnalysisProfileRepository, AnalysisProfileVersionRepository


@dataclass(frozen=True, slots=True)
class AnalysisProfileValidationView:
    key: str
    version: AnalysisProfileVersionSummary
    stage: AnalysisProfileValidationStage


def _view(
    aggregate: AnalysisProfile,
    version: AnalysisProfileVersion,
    stage: AnalysisProfileValidationStage,
) -> AnalysisProfileValidationView:
    return AnalysisProfileValidationView(key=aggregate.key, version=version.summary(), stage=stage)


async def _digest(repos: Repositories, version: AnalysisProfileVersion) -> str:
    """The digest of the references' resolved content, ProfileIncoherent unless they resolve
    to validated versions and a fitting prompt."""
    if version.references is None:
        raise InvalidProfileReferences("a profile version needs its three references")
    return (await resolve_profile_content(repos, version.references)).digest


@dataclass(frozen=True, slots=True)
class SubmitAnalysisProfileVersion:
    actor: str
    key: str
    version: int


class SubmitAnalysisProfileVersionHandler:
    """The caller must cover the content owner team. The draft's author signs at once when
    covering it, under the name recorded when the draft was opened. Both are asked from a
    read, before the write; the write re-checks the owner and (in the domain) the draft, and
    resolves the references (ProfileIncoherent otherwise) to digest their content."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(
        self, command: SubmitAnalysisProfileVersion
    ) -> AnalysisProfileValidationView:
        async with self._persistence.reading() as repos:
            aggregate = await existing_analysis_profile(repos.analysis_profiles, command.key)
            version = await existing_analysis_profile_version(
                repos.analysis_profile_versions, aggregate, command.version
            )
        team_id = aggregate.content_owner_team_id
        await ensure_analysis_profile_owner(self._membership, command.actor, team_id)
        author = version.author_oid
        author_covers = (
            author is not None
            and version.is_editable
            and await covers_team(self._membership, author, team_id)
        )
        async with self._persistence.writing() as repos:
            aggregate = await existing_analysis_profile(repos.analysis_profiles, command.key)
            ensure_still_owned_by(aggregate, team_id)
            version = await existing_analysis_profile_version(
                repos.analysis_profile_versions, aggregate, command.version
            )
            if not version.is_editable:
                raise VersionNotSubmittable(version.version, version.status.value)
            stage = version.submit(
                stage_id=uuid4(),
                analysis_profile=aggregate,
                now=self._clock.now(),
                author_covers=author_covers,
                digest=await _digest(repos, version),
            )
            await repos.analysis_profile_versions.save(version)
        return _view(aggregate, version, stage)


@dataclass(frozen=True, slots=True)
class SignAnalysisProfileVersion:
    actor: str
    key: str
    version: int
    actor_display_name: str | None = None


class SignAnalysisProfileVersionHandler:
    """The caller signs the open stage: the version is in validation (from a read), the
    caller covers the stage's SNAPSHOT team (asked with no transaction open), then the write
    re-checks the status, resolves the references again (the digest the completing
    signature stores) and records the signature (one per user)."""

    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: SignAnalysisProfileVersion) -> AnalysisProfileValidationView:
        async with self._persistence.reading() as repos:
            aggregate = await existing_analysis_profile(repos.analysis_profiles, command.key)
            version = await existing_analysis_profile_version(
                repos.analysis_profile_versions, aggregate, command.version
            )
        stage = version.ensure_signable()
        if not await covers_team(self._membership, command.actor, stage.team_id):
            raise AnalysisProfileSignerNotCovering(command.actor)
        async with self._persistence.writing() as repos:
            aggregate = await existing_analysis_profile(repos.analysis_profiles, command.key)
            version = await existing_analysis_profile_version(
                repos.analysis_profile_versions, aggregate, command.version
            )
            # A version has one stage for good: still in validation means the same snapshot.
            version.ensure_signable()
            stage = version.sign(
                signer_oid=command.actor,
                now=self._clock.now(),
                covers=True,
                digest=await _digest(repos, version),
                signer_display_name=command.actor_display_name,
            )
            await repos.analysis_profile_versions.save(version)
        return _view(aggregate, version, stage)


@dataclass(frozen=True, slots=True)
class GetAnalysisProfileValidation:
    key: str
    version: int


class GetAnalysisProfileValidationReader:
    """A version's validation stage and signatures; a version never submitted has none."""

    def __init__(
        self,
        analysis_profile: AnalysisProfileRepository,
        versions: AnalysisProfileVersionRepository,
    ) -> None:
        self._analysis_profile = analysis_profile
        self._versions = versions

    async def __call__(
        self, request: GetAnalysisProfileValidation
    ) -> AnalysisProfileValidationView:
        aggregate = await existing_analysis_profile(self._analysis_profile, request.key)
        version = await existing_analysis_profile_version(
            self._versions, aggregate, request.version
        )
        if version.validation is None:
            raise NoValidation(version.version)
        return _view(aggregate, version, version.validation)


@dataclass(frozen=True, slots=True)
class SetActiveAnalysisProfileVersion:
    """`version=None` clears the active version."""

    actor: str
    key: str
    version: int | None


class SetActiveAnalysisProfileVersionWrite:
    """Promotes or rolls back (any validated, not deprecated version), or clears."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self,
        repos: Repositories,
        aggregate: AnalysisProfile,
        command: SetActiveAnalysisProfileVersion,
    ) -> AnalysisProfile:
        target = (
            await existing_analysis_profile_version(
                repos.analysis_profile_versions, aggregate, command.version
            )
            if command.version is not None
            else None
        )
        aggregate.set_active(target, now=self._clock.now())
        await repos.analysis_profiles.save(aggregate)
        return aggregate


@dataclass(frozen=True, slots=True)
class DeprecateAnalysisProfileVersion:
    actor: str
    key: str
    version: int


class DeprecateAnalysisProfileVersionWrite:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def __call__(
        self,
        repos: Repositories,
        aggregate: AnalysisProfile,
        command: DeprecateAnalysisProfileVersion,
    ) -> AnalysisProfileVersionSummary:
        version = await existing_analysis_profile_version(
            repos.analysis_profile_versions, aggregate, command.version
        )
        version.deprecate(now=self._clock.now(), active_version_id=aggregate.active_version_id)
        await repos.analysis_profile_versions.save(version)
        return version.summary()
