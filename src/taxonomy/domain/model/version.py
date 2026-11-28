from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum, StrEnum
from uuid import UUID, uuid4

from taxonomy.domain.errors import (
    DuplicateTermCode,
    InvalidParent,
    InvalidValue,
    TermNotFound,
    VersionAlreadyOpen,
    VersionNotEditable,
)
from taxonomy.domain.model.values import Field, required_text


class VersionStatus(StrEnum):
    DRAFT = "draft"
    IN_VALIDATION = "in_validation"
    VALIDATED = "validated"


OPEN_STATUSES = frozenset({VersionStatus.DRAFT, VersionStatus.IN_VALIDATION})


class Unset(Enum):
    """An edit argument left out (distinct from None, which moves a term to the root)."""

    UNSET = "UNSET"


UNSET = Unset.UNSET


@dataclass(frozen=True, slots=True)
class Term:
    """A node of a version's tree. Immutable: an edit replaces it under the same id."""

    id: UUID
    parent_id: UUID | None
    code: str
    position: int
    fields: tuple[Field, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", required_text(self.code, "a term code"))
        if self.position < 0:
            raise InvalidValue("a position is zero or more")
        object.__setattr__(self, "fields", tuple(self.fields))


@dataclass(frozen=True, slots=True)
class VersionSummary:
    id: UUID
    taxonomy_id: UUID
    version: int
    label: str | None
    status: VersionStatus
    created_at: datetime
    validated_at: datetime | None


class TaxonomyVersion:
    """One numbered version of a taxonomy and its term tree.

    Invariants: the number starts at 1; `validated_at` is set exactly when validated; term
    codes are unique; every parent is a term of this version and the tree has no cycle; only
    a draft is edited. At most one version of a taxonomy is open (draft or in validation):
    `next_draft` checks it against the existing versions, the store guarantees it.
    """

    __slots__ = (
        "_terms",
        "created_at",
        "id",
        "label",
        "status",
        "taxonomy_id",
        "validated_at",
        "version",
    )

    def __init__(
        self,
        *,
        id: UUID,
        taxonomy_id: UUID,
        version: int,
        label: str | None,
        status: VersionStatus,
        created_at: datetime,
        validated_at: datetime | None,
        terms: Iterable[Term] = (),
    ) -> None:
        if version < 1:
            raise InvalidValue("version numbers start at 1")
        if (status is VersionStatus.VALIDATED) != (validated_at is not None):
            raise InvalidValue("validated_at is set exactly when the version is validated")
        self.id = id
        self.taxonomy_id = taxonomy_id
        self.version = version
        self.label = _label(label)
        self.status = status
        self.created_at = created_at
        self.validated_at = validated_at
        self._terms: dict[UUID, Term] = {}
        for term in terms:
            self._ensure_code_free(term.code)
            self._terms[term.id] = term
        for term in self._terms.values():
            self._ensure_parent(term.id, term.parent_id)

    # Creation

    @classmethod
    def first_draft(
        cls, *, id: UUID, taxonomy_id: UUID, now: datetime, label: str | None = None
    ) -> "TaxonomyVersion":
        return cls.next_draft(id=id, taxonomy_id=taxonomy_id, existing=(), now=now, label=label)

    @classmethod
    def next_draft(
        cls,
        *,
        id: UUID,
        taxonomy_id: UUID,
        existing: Sequence[VersionSummary],
        now: datetime,
        label: str | None = None,
        copy_of: "TaxonomyVersion | None" = None,
    ) -> "TaxonomyVersion":
        """The next draft: numbered after the highest existing version, refused while one is
        open. `copy_of` (a version of the same taxonomy) gives it a copy of that tree."""
        for summary in existing:
            if summary.status in OPEN_STATUSES:
                raise VersionAlreadyOpen(summary.version)
        if copy_of is not None and copy_of.taxonomy_id != taxonomy_id:
            raise InvalidValue("a draft copies a version of its own taxonomy")
        number = max((s.version for s in existing), default=0) + 1
        terms = _copied(copy_of.terms) if copy_of is not None else ()
        return cls(
            id=id,
            taxonomy_id=taxonomy_id,
            version=number,
            label=label,
            status=VersionStatus.DRAFT,
            created_at=now,
            validated_at=None,
            terms=terms,
        )

    # Reading

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    @property
    def is_editable(self) -> bool:
        return self.status is VersionStatus.DRAFT

    @property
    def terms(self) -> tuple[Term, ...]:
        """Every term, depth first, siblings in order."""
        ordered: list[Term] = []

        def visit(parent_id: UUID | None) -> None:
            for child in self.children_of(parent_id):
                ordered.append(child)
                visit(child.id)

        visit(None)
        return tuple(ordered)

    def children_of(self, parent_id: UUID | None) -> tuple[Term, ...]:
        children = [t for t in self._terms.values() if t.parent_id == parent_id]
        return tuple(sorted(children, key=lambda t: (t.position, t.code)))

    def term(self, term_id: UUID) -> Term:
        found = self._terms.get(term_id)
        if found is None:
            raise TermNotFound(term_id)
        return found

    def term_by_code(self, code: str) -> Term:
        for term in self._terms.values():
            if term.code == code:
                return term
        raise TermNotFound(code)

    def summary(self) -> VersionSummary:
        return VersionSummary(
            id=self.id,
            taxonomy_id=self.taxonomy_id,
            version=self.version,
            label=self.label,
            status=self.status,
            created_at=self.created_at,
            validated_at=self.validated_at,
        )

    # Editing (drafts only)

    def add_term(
        self,
        *,
        id: UUID,
        code: str,
        parent_id: UUID | None,
        fields: Iterable[Field],
        position: int | None = None,
    ) -> Term:
        """Adds a term; without a position it goes after its last sibling."""
        self._ensure_editable()
        self._ensure_parent(id, parent_id)
        term = Term(
            id=id,
            parent_id=parent_id,
            code=code,
            position=self._next_position(parent_id) if position is None else position,
            fields=tuple(fields),
        )
        self._ensure_code_free(term.code)
        self._terms[term.id] = term
        return term

    def edit_term(
        self,
        term_id: UUID,
        *,
        code: str | Unset = UNSET,
        parent_id: UUID | Unset | None = UNSET,
        position: int | Unset = UNSET,
        fields: Iterable[Field] | Unset = UNSET,
    ) -> Term:
        """Changes what is given. A term moved to another parent without a position goes
        after its new last sibling."""
        self._ensure_editable()
        current = self.term(term_id)
        edited = current
        if not isinstance(parent_id, Unset) and parent_id != current.parent_id:
            self._ensure_parent(term_id, parent_id)
            new_position = (
                self._next_position(parent_id) if isinstance(position, Unset) else position
            )
            edited = replace(edited, parent_id=parent_id, position=new_position)
        elif not isinstance(position, Unset):
            edited = replace(edited, position=position)
        if not isinstance(code, Unset):
            edited = replace(edited, code=code)
            if edited.code != current.code:
                self._ensure_code_free(edited.code)
        if not isinstance(fields, Unset):
            edited = replace(edited, fields=tuple(fields))
        self._terms[term_id] = edited
        return edited

    def remove_term(self, term_id: UUID) -> tuple[Term, ...]:
        """Removes the term and its whole subtree; returns what was removed."""
        self._ensure_editable()
        removed = [self.term(term_id)]
        frontier = [term_id]
        while frontier:
            parent = frontier.pop()
            for child in self.children_of(parent):
                removed.append(child)
                frontier.append(child.id)
        for term in removed:
            del self._terms[term.id]
        return tuple(removed)

    # Rules

    def _ensure_editable(self) -> None:
        if not self.is_editable:
            raise VersionNotEditable(self.version, self.status.value)

    def _ensure_code_free(self, code: str) -> None:
        if any(t.code == code for t in self._terms.values()):
            raise DuplicateTermCode(code)

    def _ensure_parent(self, term_id: UUID, parent_id: UUID | None) -> None:
        """The parent is a term of this version and not the term or one of its descendants."""
        ancestor = parent_id
        while ancestor is not None:
            if ancestor == term_id:
                raise InvalidParent("a term cannot be placed under itself or its descendants")
            found = self._terms.get(ancestor)
            if found is None:
                raise InvalidParent(f"the parent {ancestor} is not a term of this version")
            ancestor = found.parent_id

    def _next_position(self, parent_id: UUID | None) -> int:
        siblings = self.children_of(parent_id)
        return max((t.position for t in siblings), default=-1) + 1


def _label(label: str | None) -> str | None:
    if label is None:
        return None
    return label.strip() or None


def _copied(terms: Sequence[Term]) -> list[Term]:
    """The same tree under new ids (term ids are unique across versions)."""
    new_ids = {term.id: uuid4() for term in terms}
    return [
        replace(
            term,
            id=new_ids[term.id],
            parent_id=new_ids[term.parent_id] if term.parent_id is not None else None,
        )
        for term in terms
    ]
