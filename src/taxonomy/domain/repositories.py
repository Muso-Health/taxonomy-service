"""Repository ports, owned by the domain. Adapters translate the store's own uniqueness
guarantees into the domain's conflicts (SlugAlreadyUsed, PromptKeyAlreadyUsed,
OwnInstructionsKeyAlreadyUsed, DuplicateVersion, VersionAlreadyOpen, DuplicateTermCode): a raw
integrity error never escapes."""

from typing import Protocol
from uuid import UUID

from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import (
    OwnInstructionsVersion,
    OwnInstructionsVersionSummary,
)
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptVersion, PromptVersionSummary
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.version import TaxonomyVersion, VersionSummary


class TaxonomyRepository(Protocol):
    async def add(self, taxonomy: Taxonomy) -> None: ...

    async def get(self, taxonomy_id: UUID) -> Taxonomy | None: ...

    async def save(self, taxonomy: Taxonomy) -> None:
        """Stores the taxonomy's current metadata, countries and active version."""
        ...

    async def list(self, *, country: str | None = None, slug: str | None = None) -> list[Taxonomy]:
        """By name then id. `country`: the taxonomies applying to it, those for every
        country included."""
        ...


class TaxonomyVersionRepository(Protocol):
    async def add(self, version: TaxonomyVersion) -> None: ...

    async def get(self, taxonomy_id: UUID, version: int) -> TaxonomyVersion | None: ...

    async def get_by_id(self, version_id: UUID) -> TaxonomyVersion | None: ...

    async def summaries(self, taxonomy_id: UUID) -> list[VersionSummary]:
        """Every version of the taxonomy, by number."""
        ...

    async def save(self, version: TaxonomyVersion) -> None:
        """Stores the version's status and its current term tree."""
        ...


class PromptRepository(Protocol):
    async def add(self, prompt: Prompt) -> None: ...

    async def get(self, key: str) -> Prompt | None: ...

    async def save(self, prompt: Prompt) -> None:
        """Stores the prompt's active version and its update time (the rest is set once)."""
        ...


class PromptVersionRepository(Protocol):
    async def add(self, version: PromptVersion) -> None: ...

    async def get(self, prompt_id: UUID, version: int) -> PromptVersion | None: ...

    async def get_by_id(self, version_id: UUID) -> PromptVersion | None: ...

    async def summaries(self, prompt_id: UUID) -> list[PromptVersionSummary]:
        """Every version of the prompt, by number."""
        ...

    async def save(self, version: PromptVersion) -> None:
        """Stores the version's status, body and validation."""
        ...


class OwnInstructionsRepository(Protocol):
    async def add(self, aggregate: OwnInstructions) -> None: ...

    async def get(self, key: str) -> OwnInstructions | None: ...

    async def save(self, aggregate: OwnInstructions) -> None:
        """Stores the active version and the update time (the rest is set once)."""
        ...


class OwnInstructionsVersionRepository(Protocol):
    async def add(self, version: OwnInstructionsVersion) -> None: ...

    async def get(
        self, own_instructions_id: UUID, version: int
    ) -> OwnInstructionsVersion | None: ...

    async def get_by_id(self, version_id: UUID) -> OwnInstructionsVersion | None: ...

    async def summaries(self, own_instructions_id: UUID) -> list[OwnInstructionsVersionSummary]:
        """Every version of the own instructions, by number."""
        ...

    async def save(self, version: OwnInstructionsVersion) -> None:
        """Stores the version's status, body and validation."""
        ...
