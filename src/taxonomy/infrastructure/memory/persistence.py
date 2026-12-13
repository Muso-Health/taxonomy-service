"""In-memory adapters for fast tests and local experiments: the same contract as PostgreSQL
(tests/taxonomy/infrastructure/test_repositories.py runs against both). Entities are copied
in and out, so an aggregate is changed only by saving it; a failed write restores the store.
Writes are serialised by one lock."""

import asyncio
import copy
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID

from taxonomy.application.ports.persistence import Repositories
from taxonomy.domain.errors import (
    AnalysisProfileKeyAlreadyUsed,
    DuplicateTermCode,
    DuplicateVersion,
    OwnInstructionsKeyAlreadyUsed,
    PromptKeyAlreadyUsed,
    SlugAlreadyUsed,
    VersionAlreadyOpen,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import (
    AnalysisProfileVersion,
    AnalysisProfileVersionSummary,
)
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import (
    OwnInstructionsVersion,
    OwnInstructionsVersionSummary,
)
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptVersion, PromptVersionSummary
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import country_code
from taxonomy.domain.model.version import TaxonomyVersion, VersionSummary


@dataclass
class _State:
    taxonomies: dict[UUID, Taxonomy] = field(default_factory=dict)
    versions: dict[UUID, TaxonomyVersion] = field(default_factory=dict)
    prompts: dict[UUID, Prompt] = field(default_factory=dict)
    prompt_versions: dict[UUID, PromptVersion] = field(default_factory=dict)
    own_instructions: dict[UUID, OwnInstructions] = field(default_factory=dict)
    own_instructions_versions: dict[UUID, OwnInstructionsVersion] = field(default_factory=dict)
    analysis_profiles: dict[UUID, AnalysisProfile] = field(default_factory=dict)
    analysis_profile_versions: dict[UUID, AnalysisProfileVersion] = field(default_factory=dict)


class InMemoryTaxonomyRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, taxonomy: Taxonomy) -> None:
        if any(t.slug == taxonomy.slug for t in self._state.taxonomies.values()):
            raise SlugAlreadyUsed(taxonomy.slug)
        self._state.taxonomies[taxonomy.id] = copy.deepcopy(taxonomy)

    async def save(self, taxonomy: Taxonomy) -> None:
        """Everything but the slug, which is written once, by `add`."""
        saved = copy.deepcopy(taxonomy)
        saved.slug = self._state.taxonomies[taxonomy.id].slug
        self._state.taxonomies[taxonomy.id] = saved

    async def get(self, taxonomy_id: UUID) -> Taxonomy | None:
        found = self._state.taxonomies.get(taxonomy_id)
        return copy.deepcopy(found) if found is not None else None

    async def list(self, *, country: str | None = None, slug: str | None = None) -> list[Taxonomy]:
        wanted = country_code(country) if country is not None else None
        found = [
            copy.deepcopy(t)
            for t in self._state.taxonomies.values()
            if (wanted is None or t.applies_to(wanted)) and (slug is None or t.slug == slug)
        ]
        return sorted(found, key=lambda t: (t.name, str(t.id)))


class InMemoryTaxonomyVersionRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, version: TaxonomyVersion) -> None:
        for other in self._state.versions.values():
            if other.taxonomy_id != version.taxonomy_id:
                continue
            if other.version == version.version:
                raise DuplicateVersion(version.version)
            if other.is_open and version.is_open:
                raise VersionAlreadyOpen(other.version, other.status.value)
        self._ensure_codes_free(version)
        self._state.versions[version.id] = copy.deepcopy(version)

    async def get(self, taxonomy_id: UUID, version: int) -> TaxonomyVersion | None:
        for found in self._state.versions.values():
            if found.taxonomy_id == taxonomy_id and found.version == version:
                return copy.deepcopy(found)
        return None

    async def get_by_id(self, version_id: UUID) -> TaxonomyVersion | None:
        found = self._state.versions.get(version_id)
        return copy.deepcopy(found) if found is not None else None

    async def summaries(self, taxonomy_id: UUID) -> list[VersionSummary]:
        found = [v.summary() for v in self._state.versions.values() if v.taxonomy_id == taxonomy_id]
        return sorted(found, key=lambda s: s.version)

    async def save(self, version: TaxonomyVersion) -> None:
        self._ensure_codes_free(version)
        self._state.versions[version.id] = copy.deepcopy(version)

    def _ensure_codes_free(self, version: TaxonomyVersion) -> None:
        """What the database guarantees: a code is unique among siblings."""
        keys = [(t.parent_id, t.code) for t in version.terms]
        if len(set(keys)) != len(keys):
            raise DuplicateTermCode(next(c for p, c in keys if keys.count((p, c)) > 1))


class InMemoryPromptRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, prompt: Prompt) -> None:
        if any(p.key == prompt.key for p in self._state.prompts.values()):
            raise PromptKeyAlreadyUsed(prompt.key)
        self._state.prompts[prompt.id] = copy.deepcopy(prompt)

    async def get(self, key: str) -> Prompt | None:
        for found in self._state.prompts.values():
            if found.key == key:
                return copy.deepcopy(found)
        return None

    async def save(self, prompt: Prompt) -> None:
        self._state.prompts[prompt.id] = copy.deepcopy(prompt)


class InMemoryPromptVersionRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, version: PromptVersion) -> None:
        for other in self._state.prompt_versions.values():
            if other.prompt_id != version.prompt_id:
                continue
            if other.version == version.version:
                raise DuplicateVersion(version.version)
            if other.is_open and version.is_open:
                raise VersionAlreadyOpen(other.version, other.status.value)
        self._state.prompt_versions[version.id] = copy.deepcopy(version)

    async def get(self, prompt_id: UUID, version: int) -> PromptVersion | None:
        for found in self._state.prompt_versions.values():
            if found.prompt_id == prompt_id and found.version == version:
                return copy.deepcopy(found)
        return None

    async def get_by_id(self, version_id: UUID) -> PromptVersion | None:
        found = self._state.prompt_versions.get(version_id)
        return copy.deepcopy(found) if found is not None else None

    async def summaries(self, prompt_id: UUID) -> list[PromptVersionSummary]:
        found = [
            v.summary() for v in self._state.prompt_versions.values() if v.prompt_id == prompt_id
        ]
        return sorted(found, key=lambda s: s.version)

    async def save(self, version: PromptVersion) -> None:
        self._state.prompt_versions[version.id] = copy.deepcopy(version)


class InMemoryOwnInstructionsRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, aggregate: OwnInstructions) -> None:
        if any(o.key == aggregate.key for o in self._state.own_instructions.values()):
            raise OwnInstructionsKeyAlreadyUsed(aggregate.key)
        self._state.own_instructions[aggregate.id] = copy.deepcopy(aggregate)

    async def get(self, key: str) -> OwnInstructions | None:
        for found in self._state.own_instructions.values():
            if found.key == key:
                return copy.deepcopy(found)
        return None

    async def save(self, aggregate: OwnInstructions) -> None:
        self._state.own_instructions[aggregate.id] = copy.deepcopy(aggregate)


class InMemoryOwnInstructionsVersionRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, version: OwnInstructionsVersion) -> None:
        for other in self._state.own_instructions_versions.values():
            if other.own_instructions_id != version.own_instructions_id:
                continue
            if other.version == version.version:
                raise DuplicateVersion(version.version)
            if other.is_open and version.is_open:
                raise VersionAlreadyOpen(other.version, other.status.value)
        self._state.own_instructions_versions[version.id] = copy.deepcopy(version)

    async def get(self, own_instructions_id: UUID, version: int) -> OwnInstructionsVersion | None:
        for found in self._state.own_instructions_versions.values():
            if found.own_instructions_id == own_instructions_id and found.version == version:
                return copy.deepcopy(found)
        return None

    async def get_by_id(self, version_id: UUID) -> OwnInstructionsVersion | None:
        found = self._state.own_instructions_versions.get(version_id)
        return copy.deepcopy(found) if found is not None else None

    async def summaries(self, own_instructions_id: UUID) -> list[OwnInstructionsVersionSummary]:
        found = [
            v.summary()
            for v in self._state.own_instructions_versions.values()
            if v.own_instructions_id == own_instructions_id
        ]
        return sorted(found, key=lambda s: s.version)

    async def save(self, version: OwnInstructionsVersion) -> None:
        self._state.own_instructions_versions[version.id] = copy.deepcopy(version)


class InMemoryAnalysisProfileRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, aggregate: AnalysisProfile) -> None:
        if any(o.key == aggregate.key for o in self._state.analysis_profiles.values()):
            raise AnalysisProfileKeyAlreadyUsed(aggregate.key)
        self._state.analysis_profiles[aggregate.id] = copy.deepcopy(aggregate)

    async def get(self, key: str) -> AnalysisProfile | None:
        for found in self._state.analysis_profiles.values():
            if found.key == key:
                return copy.deepcopy(found)
        return None

    async def save(self, aggregate: AnalysisProfile) -> None:
        self._state.analysis_profiles[aggregate.id] = copy.deepcopy(aggregate)


class InMemoryAnalysisProfileVersionRepository:
    def __init__(self, state: _State) -> None:
        self._state = state

    async def add(self, version: AnalysisProfileVersion) -> None:
        for other in self._state.analysis_profile_versions.values():
            if other.analysis_profile_id != version.analysis_profile_id:
                continue
            if other.version == version.version:
                raise DuplicateVersion(version.version)
            if other.is_open and version.is_open:
                raise VersionAlreadyOpen(other.version, other.status.value)
        self._state.analysis_profile_versions[version.id] = copy.deepcopy(version)

    async def get(self, analysis_profile_id: UUID, version: int) -> AnalysisProfileVersion | None:
        for found in self._state.analysis_profile_versions.values():
            if found.analysis_profile_id == analysis_profile_id and found.version == version:
                return copy.deepcopy(found)
        return None

    async def get_by_id(self, version_id: UUID) -> AnalysisProfileVersion | None:
        found = self._state.analysis_profile_versions.get(version_id)
        return copy.deepcopy(found) if found is not None else None

    async def summaries(self, analysis_profile_id: UUID) -> list[AnalysisProfileVersionSummary]:
        found = [
            v.summary()
            for v in self._state.analysis_profile_versions.values()
            if v.analysis_profile_id == analysis_profile_id
        ]
        return sorted(found, key=lambda s: s.version)

    async def save(self, version: AnalysisProfileVersion) -> None:
        self._state.analysis_profile_versions[version.id] = copy.deepcopy(version)


class InMemoryPersistence:
    def __init__(self) -> None:
        self._state = _State()
        self._lock = asyncio.Lock()

    def _repositories(self, state: _State) -> Repositories:
        return Repositories(
            taxonomies=InMemoryTaxonomyRepository(state),
            versions=InMemoryTaxonomyVersionRepository(state),
            prompts=InMemoryPromptRepository(state),
            prompt_versions=InMemoryPromptVersionRepository(state),
            own_instructions=InMemoryOwnInstructionsRepository(state),
            own_instructions_versions=InMemoryOwnInstructionsVersionRepository(state),
            analysis_profiles=InMemoryAnalysisProfileRepository(state),
            analysis_profile_versions=InMemoryAnalysisProfileVersionRepository(state),
        )

    @asynccontextmanager
    async def writing(self) -> AsyncIterator[Repositories]:
        async with self._lock:
            snapshot = copy.deepcopy(self._state)
            try:
                yield self._repositories(self._state)
            except BaseException:
                self._state.taxonomies = snapshot.taxonomies
                self._state.versions = snapshot.versions
                self._state.prompts = snapshot.prompts
                self._state.prompt_versions = snapshot.prompt_versions
                self._state.own_instructions = snapshot.own_instructions
                self._state.own_instructions_versions = snapshot.own_instructions_versions
                self._state.analysis_profiles = snapshot.analysis_profiles
                self._state.analysis_profile_versions = snapshot.analysis_profile_versions
                raise

    @asynccontextmanager
    async def reading(self) -> AsyncIterator[Repositories]:
        yield self._repositories(self._state)

    async def is_reachable(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None
