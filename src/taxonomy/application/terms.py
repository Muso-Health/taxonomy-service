"""Write use cases on the terms of a draft. Every one loads the version (locked), lets the
domain apply the change (refused unless the version is a draft) and saves it."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.lookups import existing_version
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import UNSET, Term, Unset
from taxonomy.domain.repositories import TaxonomyVersionRepository


@dataclass(frozen=True, slots=True)
class AddTerm:
    actor: str
    taxonomy_id: UUID
    version: int
    code: str
    parent_id: UUID | None = None
    position: int | None = None
    fields: Sequence[Field] = ()


class AddTermHandler:
    def __init__(self, versions: TaxonomyVersionRepository) -> None:
        self._versions = versions

    async def __call__(self, command: AddTerm) -> Term:
        version = await existing_version(self._versions, command.taxonomy_id, command.version)
        term = version.add_term(
            id=uuid4(),
            code=command.code,
            parent_id=command.parent_id,
            position=command.position,
            fields=command.fields,
        )
        await self._versions.save(version)
        return term


@dataclass(frozen=True, slots=True)
class EditTerm:
    """Only what is given changes; `parent_id=None` moves the term to the root."""

    actor: str
    taxonomy_id: UUID
    version: int
    term_id: UUID
    code: str | Unset = UNSET
    parent_id: UUID | Unset | None = UNSET
    position: int | Unset = UNSET
    fields: Sequence[Field] | Unset = UNSET


class EditTermHandler:
    def __init__(self, versions: TaxonomyVersionRepository) -> None:
        self._versions = versions

    async def __call__(self, command: EditTerm) -> Term:
        version = await existing_version(self._versions, command.taxonomy_id, command.version)
        term = version.edit_term(
            command.term_id,
            code=command.code,
            parent_id=command.parent_id,
            position=command.position,
            fields=command.fields,
        )
        await self._versions.save(version)
        return term


@dataclass(frozen=True, slots=True)
class RemoveTerm:
    actor: str
    taxonomy_id: UUID
    version: int
    term_id: UUID


class RemoveTermHandler:
    """Removes the term and its subtree."""

    def __init__(self, versions: TaxonomyVersionRepository) -> None:
        self._versions = versions

    async def __call__(self, command: RemoveTerm) -> None:
        version = await existing_version(self._versions, command.taxonomy_id, command.version)
        version.remove_term(command.term_id)
        await self._versions.save(version)
