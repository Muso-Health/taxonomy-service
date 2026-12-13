from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from taxonomy.domain.repositories import (
    AnalysisProfileRepository,
    AnalysisProfileVersionRepository,
    OwnInstructionsRepository,
    OwnInstructionsVersionRepository,
    PromptRepository,
    PromptVersionRepository,
    TaxonomyRepository,
    TaxonomyVersionRepository,
)


@dataclass(frozen=True, slots=True)
class Repositories:
    taxonomies: TaxonomyRepository
    versions: TaxonomyVersionRepository
    prompts: PromptRepository
    prompt_versions: PromptVersionRepository
    own_instructions: OwnInstructionsRepository
    own_instructions_versions: OwnInstructionsVersionRepository
    analysis_profiles: AnalysisProfileRepository
    analysis_profile_versions: AnalysisProfileVersionRepository


class Persistence(Protocol):
    def writing(self) -> AbstractAsyncContextManager[Repositories]:
        """One transaction: committed on a clean exit, rolled back on an error. What a
        write loads is locked against concurrent writers until it ends."""
        ...

    def reading(self) -> AbstractAsyncContextManager[Repositories]:
        """A read-only, consistent snapshot."""
        ...

    async def is_reachable(self) -> bool: ...

    async def aclose(self) -> None: ...
