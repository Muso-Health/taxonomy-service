from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    AlreadySigned,
    DuplicateTermCode,
    InvalidParent,
    InvalidValue,
    SignerNotCovering,
    TermCodeImmutable,
    TermNotFound,
    VersionAlreadyOpen,
    VersionNotDeprecatable,
    VersionNotEditable,
    VersionNotInValidation,
    VersionNotSubmittable,
)
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.validation import CONTENT_OWNER, Signature, ValidationStage
from taxonomy.domain.model.values import UNSET, Field, Unset, required_text

__all__ = ["UNSET", "Unset"]  # re-exported: term edits use them


class VersionStatus(StrEnum):
    DRAFT = "draft"
    IN_VALIDATION = "in_validation"
    VALIDATED = "validated"


OPEN_STATUSES = frozenset({VersionStatus.DRAFT, VersionStatus.IN_VALIDATION})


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
    author_oid: str | None = None
    deprecated_at: datetime | None = None
    author_display_name: str | None = None


class TaxonomyVersion:
    """One numbered version of a taxonomy and its term tree.

    Invariants: the number starts at 1; `validated_at` is set exactly when validated; a term
    code is unique among its siblings (the terms with the same parent, the roots included),
    so one code may appear under different parents and a term is identified by its path of
    codes (`term_at`); every parent is a term of this version and the tree has no cycle; only
    a draft is edited. At most one version of a taxonomy is open (draft or in validation):
    `next_draft` checks it against the existing versions, the store guarantees it.

    Validation: `submit` opens the content_owner stage (draft -> in_validation), `sign` adds
    signatures; the one completing the stage validates the version, for good. A draft has no
    stage; a version in validation has an incomplete one; a validated version a complete one,
    or none when it was entered already validated (`seeded`: no signature is recorded for a
    validation that happened outside the service).
    The status only changes through these methods. A validated version may be deprecated
    (it then cannot become active); never the active one.
    """

    __slots__ = (
        "_deprecated_at",
        "_status",
        "_terms",
        "_validated_at",
        "_validation",
        "author_display_name",
        "author_oid",
        "created_at",
        "id",
        "label",
        "taxonomy_id",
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
        author_oid: str | None = None,
        validation: ValidationStage | None = None,
        terms: Iterable[Term] = (),
        deprecated_at: datetime | None = None,
        author_display_name: str | None = None,
    ) -> None:
        if version < 1:
            raise InvalidValue("version numbers start at 1")
        if (status is VersionStatus.VALIDATED) != (validated_at is not None):
            raise InvalidValue("validated_at is set exactly when the version is validated")
        _ensure_stage_matches(status, validation)
        if deprecated_at is not None and status is not VersionStatus.VALIDATED:
            raise InvalidValue("only a validated version is deprecated")
        self._deprecated_at = deprecated_at
        self.id = id
        self.taxonomy_id = taxonomy_id
        self.version = version
        self.label = _label(label)
        self._status = status
        self.created_at = created_at
        self._validated_at = validated_at
        self.author_oid = required_text(author_oid, "an author") if author_oid is not None else None
        # The author's name when opening the draft, for display (their signature at submit).
        self.author_display_name = (author_display_name or "").strip() or None
        self._validation = validation
        self._terms: dict[UUID, Term] = {}
        for term in terms:
            self._ensure_code_free(term.code, term.parent_id)
            self._terms[term.id] = term
        for term in self._terms.values():
            self._ensure_parent(term.id, term.parent_id)

    # Creation

    @classmethod
    def first_draft(
        cls,
        *,
        id: UUID,
        taxonomy_id: UUID,
        now: datetime,
        label: str | None = None,
        author_oid: str | None = None,
        author_display_name: str | None = None,
    ) -> "TaxonomyVersion":
        return cls.next_draft(
            id=id,
            taxonomy_id=taxonomy_id,
            existing=(),
            now=now,
            label=label,
            author_oid=author_oid,
            author_display_name=author_display_name,
        )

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
        author_oid: str | None = None,
        author_display_name: str | None = None,
    ) -> "TaxonomyVersion":
        """The next draft: numbered after the highest existing version, refused while one is
        open. `copy_of` (a version of the same taxonomy) gives it a copy of that tree. The
        author is who opened it (auto-signs on submission when covering, under
        `author_display_name`, their name when opening it)."""
        cls.ensure_none_open(existing)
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
            author_oid=author_oid,
            terms=terms,
            author_display_name=author_display_name,
        )

    @staticmethod
    def ensure_none_open(existing: Sequence[VersionSummary]) -> None:
        """A new draft opens only when no version of the taxonomy is open."""
        for summary in existing:
            if summary.status in OPEN_STATUSES:
                raise VersionAlreadyOpen(summary.version, summary.status.value)

    @classmethod
    def seeded(
        cls,
        *,
        id: UUID,
        taxonomy_id: UUID,
        now: datetime,
        terms: Iterable[Term],
        label: str | None = None,
    ) -> "TaxonomyVersion":
        """Version 1 of a new taxonomy, entered already validated (an operational seed of
        content validated outside the service): validated now, with its tree, no author, no
        validation stage and so no signature."""
        return cls(
            id=id,
            taxonomy_id=taxonomy_id,
            version=1,
            label=label,
            status=VersionStatus.VALIDATED,
            created_at=now,
            validated_at=now,
            terms=terms,
        )

    # Reading

    @property
    def status(self) -> VersionStatus:
        return self._status

    @property
    def validated_at(self) -> datetime | None:
        return self._validated_at

    @property
    def validation(self) -> ValidationStage | None:
        return self._validation

    @property
    def deprecated_at(self) -> datetime | None:
        return self._deprecated_at

    @property
    def is_validated(self) -> bool:
        return self._status is VersionStatus.VALIDATED

    @property
    def is_deprecated(self) -> bool:
        return self._deprecated_at is not None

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

    def term_at(self, *path: str) -> Term:
        """The term reached from the roots by this path of codes: `term_at("other")` is the
        root term "other", `term_at("other", "other")` its child "other"."""
        if not path:
            raise InvalidValue("a path has at least one code")
        found: Term | None = None
        for code in path:
            parent_id = found.id if found is not None else None
            found = self._child(parent_id, code)
            if found is None:
                raise TermNotFound("/".join(path))
        assert found is not None
        return found

    def _child(self, parent_id: UUID | None, code: str) -> Term | None:
        return next(
            (t for t in self._terms.values() if t.parent_id == parent_id and t.code == code),
            None,
        )

    def summary(self) -> VersionSummary:
        return VersionSummary(
            id=self.id,
            taxonomy_id=self.taxonomy_id,
            version=self.version,
            label=self.label,
            status=self.status,
            created_at=self.created_at,
            validated_at=self.validated_at,
            author_oid=self.author_oid,
            deprecated_at=self.deprecated_at,
            author_display_name=self.author_display_name,
        )

    # Lifecycle after validation

    def deprecate(self, *, now: datetime, active_version_id: UUID | None) -> None:
        """Marks a validated version deprecated (again: no change). `active_version_id`: the
        taxonomy's active version, which cannot be deprecated."""
        if self._status is not VersionStatus.VALIDATED:
            raise VersionNotDeprecatable(self.version, self._status.value)
        if self.id == active_version_id:
            raise ActiveVersionDeprecation(self.version)
        if self._deprecated_at is None:
            self._deprecated_at = now

    # Validation

    def submit(
        self,
        *,
        stage_id: UUID,
        taxonomy: Taxonomy,
        now: datetime,
        author_covers: bool,
    ) -> ValidationStage:
        """Opens the content_owner stage with a snapshot of the taxonomy's team, countries and
        required signatures. `author_covers`: whether the author covers that team for those
        countries; then the author signs at once (which may complete the stage), under the
        name recorded when the draft was opened (None when unknown), whoever submits."""
        if self._status is not VersionStatus.DRAFT:
            raise VersionNotSubmittable(self.version, self._status.value)
        if taxonomy.id != self.taxonomy_id:
            raise InvalidValue("a version is submitted with its own taxonomy")
        self._validation = ValidationStage(
            id=stage_id,
            role=CONTENT_OWNER,
            team_id=taxonomy.content_owner_team_id,
            countries=taxonomy.countries,
            required_signatures=taxonomy.required_signatures,
            opened_at=now,
        )
        self._status = VersionStatus.IN_VALIDATION
        if author_covers and self.author_oid is not None:
            self._add_signature(Signature(self.author_oid, now, self.author_display_name))
        return self._validation

    def sign(
        self,
        *,
        signer_oid: str,
        now: datetime,
        covers: bool,
        signer_display_name: str | None = None,
    ) -> ValidationStage:
        """Rules, in order: the version is in validation; the signer covers the stage's team
        for its countries (`covers`, asked of the membership port); one signature per user."""
        stage = self.ensure_signable()
        if not covers:
            raise SignerNotCovering(signer_oid)
        if stage.signed_by(signer_oid):
            raise AlreadySigned(signer_oid)
        self._add_signature(Signature(signer_oid, now, signer_display_name))
        assert self._validation is not None
        return self._validation

    def ensure_signable(self) -> ValidationStage:
        """The open stage; VersionNotInValidation unless the version is in validation."""
        stage = self._validation
        if self._status is not VersionStatus.IN_VALIDATION or stage is None:
            raise VersionNotInValidation(self.version, self._status.value)
        return stage

    def _add_signature(self, signature: Signature) -> None:
        assert self._validation is not None
        self._validation = self._validation.with_signature(signature)
        if self._validation.is_complete:
            self._status = VersionStatus.VALIDATED
            self._validated_at = signature.signed_at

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
        self._ensure_code_free(term.code, term.parent_id)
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
        after its new last sibling. The code is immutable: given, it must be the term's own."""
        self._ensure_editable()
        current = self.term(term_id)
        if not isinstance(code, Unset) and code != current.code:
            raise TermCodeImmutable(current.code)
        edited = current
        if not isinstance(parent_id, Unset) and parent_id != current.parent_id:
            self._ensure_parent(term_id, parent_id)
            new_position = (
                self._next_position(parent_id) if isinstance(position, Unset) else position
            )
            edited = replace(edited, parent_id=parent_id, position=new_position)
        elif not isinstance(position, Unset):
            edited = replace(edited, position=position)
        if edited.parent_id != current.parent_id:
            self._ensure_code_free(edited.code, edited.parent_id, besides=term_id)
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

    def _ensure_code_free(
        self, code: str, parent_id: UUID | None, *, besides: UUID | None = None
    ) -> None:
        """No sibling (same parent; `besides`: the term itself, when edited) has the code."""
        found = self._child(parent_id, code)
        if found is not None and found.id != besides:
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


def _ensure_stage_matches(status: VersionStatus, stage: ValidationStage | None) -> None:
    if status is VersionStatus.DRAFT:
        if stage is not None:
            raise InvalidValue("a draft has no validation stage")
        return
    if stage is None:
        if status is VersionStatus.VALIDATED:
            return  # entered already validated (`seeded`)
        raise InvalidValue(f"a version {status.value} has a validation stage")
    if (status is VersionStatus.VALIDATED) != stage.is_complete:
        raise InvalidValue("a version is validated exactly when its stage has its signatures")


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
