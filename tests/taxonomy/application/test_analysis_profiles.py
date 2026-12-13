"""The analysis profile use cases on the in-memory adapters: the lifecycle, coverage asked
before any write opens, and at submit and signature the coherence of the references (each a
validated version, the prompt holding {taxonomy} exactly once) and the digest of their
resolved content, refused as a whole when incoherent."""

from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from taxonomy.application.analysis_profile_authorization import AsAnalysisProfileOwner
from taxonomy.application.analysis_profile_governance import (
    DeprecateAnalysisProfileVersion,
    DeprecateAnalysisProfileVersionWrite,
    GetAnalysisProfileValidation,
    GetAnalysisProfileValidationReader,
    SetActiveAnalysisProfileVersion,
    SetActiveAnalysisProfileVersionWrite,
    SignAnalysisProfileVersion,
    SignAnalysisProfileVersionHandler,
    SubmitAnalysisProfileVersion,
    SubmitAnalysisProfileVersionHandler,
)
from taxonomy.application.analysis_profiles import (
    AnalysisProfileDetailReader,
    CreateAnalysisProfile,
    CreateAnalysisProfileHandler,
    GetAnalysisProfileDetail,
    OpenAnalysisProfileDraft,
    OpenAnalysisProfileDraftWrite,
    ResolveAnalysisProfile,
    ResolveAnalysisProfileReader,
    SetAnalysisProfileReferences,
    set_analysis_profile_references,
)
from taxonomy.application.errors import (
    AnalysisProfileNotAuthorized,
    AnalysisProfileNotFound,
    AnalysisProfileVersionNotFound,
    NoActiveAnalysisProfileVersion,
    NoActiveAnalysisProfileVersionToCopy,
    NoValidation,
    ProfileIncoherent,
    ProfilePromptPlaceholder,
    ProfileReferenceNotFound,
    ProfileReferenceNotValidated,
)
from taxonomy.application.ports.persistence import Repositories
from taxonomy.application.queries import content_of
from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    AnalysisProfileKeyAlreadyUsed,
    AnalysisProfileSignerNotCovering,
    InvalidProfileReferences,
    VersionAlreadyOpen,
    VersionNotActivatable,
    VersionNotEditable,
)
from taxonomy.domain.model.analysis_profile_version import ProfileReferences
from taxonomy.domain.model.profile_digest import profile_digest
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus
from tests.taxonomy.application.test_own_instructions import CheckedMembership, FixedClock, Store
from tests.taxonomy.domain.builders import NOW, TEAM, a_taxonomy, a_version, label
from tests.taxonomy.domain.own_instructions_builders import (
    an_own_instructions_version,
    own_instructions,
)
from tests.taxonomy.domain.prompt_builders import a_prompt, a_prompt_version

ACTOR, OTHER = "actor-oid", "other-oid"
KEY = "default"
PROMPT_BODY = "Classify the feedback against:\n{taxonomy}\n"
NO_PLACEHOLDER = "Classify the feedback.\n"
OWN_BODY = "malaria: palu; paludisme\nfever: fièvre\n"
REFERENCES = ProfileReferences(
    taxonomy_slug="community-feedback",
    taxonomy_version=1,
    prompt_key="classify",
    prompt_version=1,
    own_instructions_key="entities",
    own_instructions_version=1,
)


def _terms(first: int, second: int) -> tuple[Term, ...]:
    root = uuid4()
    return (
        Term(id=root, parent_id=None, code="health", position=first, fields=(label("Santé"),)),
        Term(id=uuid4(), parent_id=root, code="fever", position=0, fields=(label("Fièvre"),)),
        Term(id=uuid4(), parent_id=None, code="safety", position=second, fields=()),
    )


class World:
    """A store holding, by stable handles: the taxonomy `community-feedback` (version 1
    validated, 2 a draft), the prompt `classify` (1 validated with the placeholder, 2
    validated without, 3 a draft), the own instructions `entities` (1 validated, 2 in
    validation)."""

    def __init__(self) -> None:
        self.store = Store()
        self.membership = CheckedMembership(self.store)
        self.membership.grant(ACTOR, TEAM)
        self.clock = FixedClock()

    async def seed(self) -> None:
        async with self.store.writing() as repos:
            await self._taxonomy(repos, "community-feedback", _terms(0, 1))
            prompt = a_prompt(key="classify")
            await repos.prompts.add(prompt)
            for number, status, body in (
                (1, VersionStatus.VALIDATED, PROMPT_BODY),
                (2, VersionStatus.VALIDATED, NO_PLACEHOLDER),
                (3, VersionStatus.DRAFT, PROMPT_BODY),
            ):
                await repos.prompt_versions.add(
                    a_prompt_version(prompt.id, version=number, status=status, body=body)
                )
            own = own_instructions(key="entities")
            await repos.own_instructions.add(own)
            await repos.own_instructions_versions.add(
                an_own_instructions_version(own.id, status=VersionStatus.VALIDATED, body=OWN_BODY)
            )
            await repos.own_instructions_versions.add(
                an_own_instructions_version(own.id, version=2, status=VersionStatus.IN_VALIDATION)
            )

    async def _taxonomy(self, repos: Repositories, slug: str, terms: tuple[Term, ...]) -> None:
        taxonomy = a_taxonomy(slug=slug)
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(
            TaxonomyVersion.seeded(id=uuid4(), taxonomy_id=taxonomy.id, now=NOW, terms=terms)
        )
        await repos.versions.add(a_version(taxonomy.id, version=2))

    async def create(
        self,
        references: ProfileReferences | None = REFERENCES,
        key: str = KEY,
        actor: str = ACTOR,
    ) -> Any:
        handler = CreateAnalysisProfileHandler(self.store, self.membership, self.clock)
        return await handler(
            CreateAnalysisProfile(
                actor=actor,
                key=key,
                name="Default",
                description="The analyser's profile",
                content_owner_team_id=TEAM,
                references=references,
                actor_display_name="Actor",
            )
        )

    def as_owner(self, write: Any) -> Any:
        return AsAnalysisProfileOwner(self.store, self.membership, write)

    async def submit(self, version: int = 1, actor: str = ACTOR, key: str = KEY) -> Any:
        handler = SubmitAnalysisProfileVersionHandler(self.store, self.membership, self.clock)
        return await handler(SubmitAnalysisProfileVersion(actor=actor, key=key, version=version))

    async def sign(self, version: int, actor: str) -> Any:
        handler = SignAnalysisProfileVersionHandler(self.store, self.membership, self.clock)
        return await handler(
            SignAnalysisProfileVersion(
                actor=actor, key=KEY, version=version, actor_display_name="Signer"
            )
        )

    async def set_references(
        self, version: int, references: ProfileReferences, actor: str = ACTOR
    ) -> Any:
        return await self.as_owner(set_analysis_profile_references)(
            SetAnalysisProfileReferences(
                actor=actor, key=KEY, version=version, references=references
            )
        )

    async def open_draft(self, copy_from: int | None = None) -> Any:
        return await self.as_owner(OpenAnalysisProfileDraftWrite(self.clock))(
            OpenAnalysisProfileDraft(actor=ACTOR, key=KEY, copy_from_version=copy_from)
        )

    async def activate(self, version: int | None) -> Any:
        return await self.as_owner(SetActiveAnalysisProfileVersionWrite(self.clock))(
            SetActiveAnalysisProfileVersion(actor=ACTOR, key=KEY, version=version)
        )

    async def deprecate(self, version: int) -> Any:
        return await self.as_owner(DeprecateAnalysisProfileVersionWrite(self.clock))(
            DeprecateAnalysisProfileVersion(actor=ACTOR, key=KEY, version=version)
        )

    async def resolve(self, version: int | None = None) -> Any:
        async with self.store.reading() as repos:
            return await ResolveAnalysisProfileReader(repos)(ResolveAnalysisProfile(KEY, version))

    async def detail(self, actor: str = ACTOR) -> Any:
        reader = AnalysisProfileDetailReader(self.store, self.membership)
        return await reader(GetAnalysisProfileDetail(actor=actor, key=KEY))

    async def validation(self, version: int) -> Any:
        async with self.store.reading() as repos:
            reader = GetAnalysisProfileValidationReader(
                repos.analysis_profiles, repos.analysis_profile_versions
            )
            return await reader(GetAnalysisProfileValidation(key=KEY, version=version))

    async def version_status(self, version: int = 1) -> tuple[VersionStatus, str | None, bool]:
        detail = await self.detail()
        found = next(v for v in detail.versions if v.version == version)
        async with self.store.reading() as repos:
            loaded = await repos.analysis_profile_versions.get(detail.analysis_profile.id, version)
        assert loaded is not None
        return found.status, found.digest, loaded.validation is not None


@pytest.fixture
async def world() -> World:
    built = World()
    await built.seed()
    return built


def expected_digest(prompt_body: str = PROMPT_BODY) -> str:
    terms = content_of(
        TaxonomyVersion.seeded(id=uuid4(), taxonomy_id=uuid4(), now=NOW, terms=_terms(0, 1))
    ).terms
    return profile_digest(terms, prompt_body, OWN_BODY)


async def test_end_to_end_create_submit_validate_with_its_digest_activate_and_read(
    world: World,
) -> None:
    created = await world.create()
    assert (created.draft.references, created.draft.digest) == (REFERENCES, None)
    view = await world.submit(1)
    assert view.version.status is VersionStatus.VALIDATED
    assert view.version.digest == expected_digest()
    assert [(s.signer_oid, s.signer_display_name) for s in view.stage.signatures] == [
        (ACTOR, "Actor")
    ]
    await world.activate(1)
    resolved = await world.resolve()
    assert (resolved.version.version, resolved.version.digest) == (1, expected_digest())
    content = resolved.content
    assert [t.code for t in content.taxonomy.terms] == ["health", "safety"]
    assert content.taxonomy.version.version == 1
    assert (content.prompt.version, content.prompt.body) == (1, PROMPT_BODY)
    assert (content.own_instructions.version, content.own_instructions.body) == (1, OWN_BODY)
    assert content.digest == resolved.version.digest
    assert world.store.writes == 4  # the seed, create, submit, activate


async def test_the_digest_follows_the_content_not_the_handles_or_positions(world: World) -> None:
    async with world.store.writing() as repos:
        # The same tree under another slug, in the same order with other position numbers.
        await world._taxonomy(repos, "same-content", _terms(5, 40))
    await world.create()
    await world.create(key="other", references=replace(REFERENCES, taxonomy_slug="same-content"))
    first = (await world.submit(1)).version.digest
    second = (await world.submit(1, key="other")).version.digest
    assert first == second == expected_digest()


async def test_another_piece_gives_another_digest(world: World) -> None:
    async with world.store.writing() as repos:
        await world._taxonomy(repos, "reordered", _terms(1, 0))
    await world.create()
    await world.create(key="other", references=replace(REFERENCES, taxonomy_slug="reordered"))
    assert (await world.submit(1)).version.digest != (
        await world.submit(1, key="other")
    ).version.digest


@pytest.mark.parametrize(
    ("changes", "what", "status"),
    [
        ({"taxonomy_version": 2}, "taxonomy 'community-feedback' version 2", "draft"),
        ({"prompt_version": 3}, "prompt 'classify' version 3", "draft"),
        ({"own_instructions_version": 2}, "own instructions 'entities' version 2", "in_validation"),
    ],
)
async def test_a_reference_to_a_version_not_validated_is_refused(
    world: World, changes: dict[str, Any], what: str, status: str
) -> None:
    await world.create(references=replace(REFERENCES, **changes))
    with pytest.raises(ProfileReferenceNotValidated) as caught:
        await world.submit(1)
    assert isinstance(caught.value, ProfileIncoherent)
    assert what in str(caught.value) and f"which is {status}" in str(caught.value)
    assert await world.version_status() == (VersionStatus.DRAFT, None, False)


@pytest.mark.parametrize(
    "changes",
    [
        {"taxonomy_slug": "nothing"},
        {"taxonomy_version": 9},
        {"prompt_key": "nothing"},
        {"prompt_version": 9},
        {"own_instructions_key": "nothing"},
        {"own_instructions_version": 9},
    ],
)
async def test_a_reference_to_nothing_is_refused(world: World, changes: dict[str, Any]) -> None:
    await world.create(references=replace(REFERENCES, **changes))
    with pytest.raises(ProfileReferenceNotFound):
        await world.submit(1)
    assert await world.version_status() == (VersionStatus.DRAFT, None, False)


async def test_a_prompt_without_the_placeholder_is_refused(world: World) -> None:
    await world.create(references=replace(REFERENCES, prompt_version=2))
    with pytest.raises(ProfilePromptPlaceholder) as caught:
        await world.submit(1)
    assert "{taxonomy}" in str(caught.value) and "0 times" in str(caught.value)
    assert await world.version_status() == (VersionStatus.DRAFT, None, False)


async def test_a_prompt_with_the_placeholder_twice_is_refused(world: World) -> None:
    """A validated prompt cannot hold it twice (prompt_body); the profile checks anyway."""
    async with world.store.writing() as repos:
        prompt = a_prompt(key="doubled")
        await repos.prompts.add(prompt)
        doubled = a_prompt_version(prompt.id, status=VersionStatus.VALIDATED)
        doubled._body = "{taxonomy}\n{taxonomy}\n"
        await repos.prompt_versions.add(doubled)
    await world.create(references=replace(REFERENCES, prompt_key="doubled"))
    with pytest.raises(ProfilePromptPlaceholder, match="2 times"):
        await world.submit(1)


async def test_a_draft_without_references_is_not_submitted(world: World) -> None:
    await world.create(references=None)
    with pytest.raises(InvalidProfileReferences):
        await world.submit(1)
    await world.set_references(1, REFERENCES)
    assert (await world.submit(1)).version.status is VersionStatus.VALIDATED


async def test_a_deprecated_referenced_version_still_counts(world: World) -> None:
    async with world.store.writing() as repos:
        own = await repos.own_instructions.get("entities")
        assert own is not None
        version = await repos.own_instructions_versions.get(own.id, 1)
        assert version is not None
        version.deprecate(now=NOW, active_version_id=None)
        await repos.own_instructions_versions.save(version)
    await world.create()
    assert (await world.submit(1)).version.digest == expected_digest()


async def test_the_completing_signature_stores_the_digest(world: World) -> None:
    await world.create()
    world.membership.revoke(ACTOR, TEAM)
    world.membership.grant(OTHER, TEAM)
    pending = await world.submit(1, actor=OTHER)  # the author no longer covers: no signature
    assert (pending.version.status, pending.version.digest) == (VersionStatus.IN_VALIDATION, None)
    signed = await world.sign(1, OTHER)
    assert (signed.version.status, signed.version.digest) == (
        VersionStatus.VALIDATED,
        expected_digest(),
    )
    assert (await world.validation(1)).version.digest == expected_digest()


async def test_a_signer_covers_the_stage_and_membership_is_never_asked_in_a_write(
    world: World,
) -> None:
    await world.create()
    world.membership.revoke(ACTOR, TEAM)
    world.membership.grant(OTHER, TEAM)
    await world.submit(1, actor=OTHER)
    with pytest.raises(AnalysisProfileSignerNotCovering):
        await world.sign(1, "stranger")
    assert world.membership.asked and all(c == frozenset() for _, c in world.membership.asked)


async def test_only_a_covering_caller_creates_and_changes_a_profile(world: World) -> None:
    with pytest.raises(AnalysisProfileNotAuthorized):
        await world.create(actor=OTHER)
    with pytest.raises(AnalysisProfileNotFound):
        await world.detail()
    await world.create()
    with pytest.raises(AnalysisProfileKeyAlreadyUsed):
        await world.create()
    with pytest.raises(AnalysisProfileNotAuthorized):
        await world.set_references(1, REFERENCES, actor=OTHER)
    with pytest.raises(AnalysisProfileNotAuthorized):
        await world.submit(1, actor=OTHER)
    assert not (await world.detail(actor=OTHER)).can_edit


async def test_drafts_copy_references_and_only_a_draft_is_edited(world: World) -> None:
    await world.create()
    with pytest.raises(VersionAlreadyOpen):
        await world.open_draft()
    await world.submit(1)
    with pytest.raises(VersionNotEditable):
        await world.set_references(1, replace(REFERENCES, prompt_version=2))
    with pytest.raises(NoActiveAnalysisProfileVersionToCopy):
        await world.open_draft()
    draft = await world.open_draft(copy_from=1)
    assert (draft.version, draft.references, draft.digest) == (2, REFERENCES, None)
    edited = await world.set_references(2, replace(REFERENCES, prompt_version=2))
    assert edited.references.prompt_version == 2


async def test_activation_deprecation_and_the_backend_read(world: World) -> None:
    await world.create()
    with pytest.raises(VersionNotActivatable):
        await world.activate(1)
    with pytest.raises(AnalysisProfileVersionNotFound):
        await world.resolve(1)  # a draft is not found by backends
    with pytest.raises(NoValidation):
        await world.validation(1)
    await world.submit(1)
    with pytest.raises(NoActiveAnalysisProfileVersion):
        await world.resolve()
    await world.activate(1)
    with pytest.raises(ActiveVersionDeprecation):
        await world.deprecate(1)
    await world.open_draft(copy_from=1)
    await world.submit(2)
    await world.activate(2)
    await world.deprecate(1)
    deprecated = await world.resolve(1)  # still served by number
    assert deprecated.version.deprecated_at is not None
    assert (await world.resolve()).version.version == 2
    assert (await world.detail()).active_version == 2
    with pytest.raises(AnalysisProfileVersionNotFound):
        await world.resolve(9)
