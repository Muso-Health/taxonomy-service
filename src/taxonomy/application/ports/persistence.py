from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from taxonomy.domain.repositories import TaxonomyRepository, TaxonomyVersionRepository


@dataclass(frozen=True, slots=True)
class Repositories:
    taxonomies: TaxonomyRepository
    versions: TaxonomyVersionRepository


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
