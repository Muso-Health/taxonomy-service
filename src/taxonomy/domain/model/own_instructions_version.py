from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    AlreadySigned,
    InvalidOwnInstructionsBody,
    InvalidValue,
    OwnInstructionsSignerNotCovering,
    VersionAlreadyOpen,
    VersionNotDeprecatable,
    VersionNotEditable,
    VersionNotInValidation,
    VersionNotSubmittable,
)
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.validation import CONTENT_OWNER, ROLES, Signature
from taxonomy.domain.model.values import required_text
from taxonomy.domain.model.version import OPEN_STATUSES, VersionStatus


def own_instructions_body(value: str) -> str:
    """An entity dictionary ready for validation, exactly as given: not blank; read line by
    line, blank lines skipped, every other line is `label: term[; term]*`, split at its first
    colon. The label (trimmed) is not empty and used by no other line; the terms are split on
    ";" and trimmed, and at least one of them is not empty (empty ones are ignored)."""
    if not value.strip():
        raise InvalidOwnInstructionsBody("an own instructions body is required")
    labels: dict[str, int] = {}
    for number, line in enumerate(value.splitlines(), start=1):
        if not line.strip():
            continue
        label, colon, terms = line.partition(":")
        label = label.strip()
        if not colon:
            raise InvalidOwnInstructionsBody(
                f"line {number} is not of the form 'label: term; term' (no colon)"
            )
        if not label:
            raise InvalidOwnInstructionsBody(f"line {number} has no label before its colon")
        if not any(term.strip() for term in terms.split(";")):
            raise InvalidOwnInstructionsBody(f"line {number} ({label!r}) has no term")
        if label in labels:
            raise InvalidOwnInstructionsBody(
                f"the label {label!r} on line {number} is already on line {labels[label]}"
            )
        labels[label] = number
    return value


@dataclass(frozen=True, slots=True)
class OwnInstructionsValidationStage:
    """The single validation stage of a submitted version (role content_owner). The team and
    required signatures are SNAPSHOTS of the own instructions at submission. Signatures in signing
    order, one per signer."""

    id: UUID
    role: str
    team_id: UUID
    required_signatures: int
    opened_at: datetime
    signatures: tuple[Signature, ...] = ()

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise InvalidValue(f"unknown validation role {self.role!r}")
        if self.required_signatures < 1:
            raise InvalidValue("a stage requires at least one signature")
        object.__setattr__(self, "signatures", tuple(self.signatures))
        signers = [s.signer_oid for s in self.signatures]
        if len(set(signers)) != len(signers):
            raise InvalidValue("a user signs a stage at most once")

    @property
    def is_complete(self) -> bool:
        return len(self.signatures) >= self.required_signatures

    def signed_by(self, oid: str) -> bool:
        return any(s.signer_oid == oid for s in self.signatures)

    def with_signature(self, signature: Signature) -> "OwnInstructionsValidationStage":
        return replace(self, signatures=(*self.signatures, signature))


@dataclass(frozen=True, slots=True)
class OwnInstructionsVersionSummary:
    id: UUID
    own_instructions_id: UUID
    version: int
    label: str | None
    status: VersionStatus
    body: str
    created_at: datetime
    validated_at: datetime | None
    author_oid: str | None
    deprecated_at: datetime | None
    author_display_name: str | None


class OwnInstructionsVersion:
    """One numbered version of own instructions and its body, an entity dictionary.

    Invariants: the number starts at 1; `validated_at` is set exactly when validated; only a
    draft is edited. A draft may be opened before its body is written (then ""), but a body
    given or edited is a valid dictionary (`own_instructions_body`); checked again at submit:
    a version past draft always has such a body. At most one version of own instructions is
    open: `next_draft` checks it against the existing versions, the store
    guarantees it.

    Validation: `submit` opens the content_owner stage (draft -> in_validation), `sign` adds
    signatures; the one completing the stage validates the version, for good. A draft has no
    stage, a version in validation an incomplete one, a validated version a complete one.
    The status only changes through these methods. A validated version may be deprecated
    (it then cannot become active); never the active one.
    """

    __slots__ = (
        "_body",
        "_deprecated_at",
        "_status",
        "_validated_at",
        "_validation",
        "author_display_name",
        "author_oid",
        "created_at",
        "id",
        "label",
        "own_instructions_id",
        "version",
    )

    def __init__(
        self,
        *,
        id: UUID,
        own_instructions_id: UUID,
        version: int,
        label: str | None,
        status: VersionStatus,
        body: str,
        created_at: datetime,
        validated_at: datetime | None,
        author_oid: str | None = None,
        validation: OwnInstructionsValidationStage | None = None,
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
        self._body = body if status is VersionStatus.DRAFT else own_instructions_body(body)
        self._deprecated_at = deprecated_at
        self.id = id
        self.own_instructions_id = own_instructions_id
        self.version = version
        self.label = (label or "").strip() or None
        self._status = status
        self.created_at = created_at
        self._validated_at = validated_at
        self.author_oid = required_text(author_oid, "an author") if author_oid is not None else None
        # The author's name when opening the draft, for display (their signature at submit).
        self.author_display_name = (author_display_name or "").strip() or None
        self._validation = validation

    # Creation

    @classmethod
    def first_draft(
        cls,
        *,
        id: UUID,
        own_instructions_id: UUID,
        now: datetime,
        body: str | None = None,
        label: str | None = None,
        author_oid: str | None = None,
        author_display_name: str | None = None,
    ) -> "OwnInstructionsVersion":
        """`body`: validated when given; None: to be written."""
        return cls(
            id=id,
            own_instructions_id=own_instructions_id,
            version=1,
            label=label,
            status=VersionStatus.DRAFT,
            body=own_instructions_body(body) if body is not None else "",
            created_at=now,
            validated_at=None,
            author_oid=author_oid,
            author_display_name=author_display_name,
        )

    @classmethod
    def next_draft(
        cls,
        *,
        id: UUID,
        own_instructions_id: UUID,
        existing: Sequence[OwnInstructionsVersionSummary],
        now: datetime,
        copy_of: "OwnInstructionsVersion | None",
        label: str | None = None,
        author_oid: str | None = None,
        author_display_name: str | None = None,
    ) -> "OwnInstructionsVersion":
        """The next draft: numbered after the highest existing version, refused while one is
        open. `copy_of` (a version of the same resource) gives it its body."""
        cls.ensure_none_open(existing)
        if copy_of is not None and copy_of.own_instructions_id != own_instructions_id:
            raise InvalidValue("a draft copies a version of its own resource")
        return cls(
            id=id,
            own_instructions_id=own_instructions_id,
            version=max((s.version for s in existing), default=0) + 1,
            label=label,
            status=VersionStatus.DRAFT,
            body=copy_of.body if copy_of is not None else "",
            created_at=now,
            validated_at=None,
            author_oid=author_oid,
            author_display_name=author_display_name,
        )

    @staticmethod
    def ensure_none_open(existing: Sequence[OwnInstructionsVersionSummary]) -> None:
        """A new draft opens only when no version of the resource is open."""
        for summary in existing:
            if summary.status in OPEN_STATUSES:
                raise VersionAlreadyOpen(summary.version, summary.status.value)

    # Reading

    @property
    def status(self) -> VersionStatus:
        return self._status

    @property
    def body(self) -> str:
        return self._body

    @property
    def validated_at(self) -> datetime | None:
        return self._validated_at

    @property
    def validation(self) -> OwnInstructionsValidationStage | None:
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
        return self._status in OPEN_STATUSES

    @property
    def is_editable(self) -> bool:
        return self._status is VersionStatus.DRAFT

    def summary(self) -> OwnInstructionsVersionSummary:
        return OwnInstructionsVersionSummary(
            id=self.id,
            own_instructions_id=self.own_instructions_id,
            version=self.version,
            label=self.label,
            status=self.status,
            body=self.body,
            created_at=self.created_at,
            validated_at=self.validated_at,
            author_oid=self.author_oid,
            deprecated_at=self.deprecated_at,
            author_display_name=self.author_display_name,
        )

    # Editing (drafts only)

    def edit_body(self, body: str) -> None:
        self._ensure_editable()
        self._body = own_instructions_body(body)

    def _ensure_editable(self) -> None:
        if not self.is_editable:
            raise VersionNotEditable(self.version, self.status.value)

    # Validation

    def submit(
        self,
        *,
        stage_id: UUID,
        own_instructions: OwnInstructions,
        now: datetime,
        author_covers: bool,
    ) -> OwnInstructionsValidationStage:
        """Opens the content_owner stage with a snapshot of the resource's team and required
        signatures; the body must be valid. `author_covers`: whether the author covers that
        team; then the author signs at once (which may complete the stage), under the name
        recorded when the draft was opened (None when unknown), whoever submits."""
        if self._status is not VersionStatus.DRAFT:
            raise VersionNotSubmittable(self.version, self._status.value)
        if own_instructions.id != self.own_instructions_id:
            raise InvalidValue("a version is submitted with its own resource")
        own_instructions_body(self._body)
        self._validation = OwnInstructionsValidationStage(
            id=stage_id,
            role=CONTENT_OWNER,
            team_id=own_instructions.content_owner_team_id,
            required_signatures=own_instructions.required_signatures,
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
    ) -> OwnInstructionsValidationStage:
        """Rules, in order: the version is in validation; the signer covers the stage's team
        (`covers`, asked of the membership port); one signature per user."""
        stage = self.ensure_signable()
        if not covers:
            raise OwnInstructionsSignerNotCovering(signer_oid)
        if stage.signed_by(signer_oid):
            raise AlreadySigned(signer_oid)
        self._add_signature(Signature(signer_oid, now, signer_display_name))
        assert self._validation is not None
        return self._validation

    def ensure_signable(self) -> OwnInstructionsValidationStage:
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

    # Lifecycle after validation

    def deprecate(self, *, now: datetime, active_version_id: UUID | None) -> None:
        """Marks a validated version deprecated (again: no change). `active_version_id`: the
        resource's active version, which cannot be deprecated."""
        if self._status is not VersionStatus.VALIDATED:
            raise VersionNotDeprecatable(self.version, self._status.value)
        if self.id == active_version_id:
            raise ActiveVersionDeprecation(self.version)
        if self._deprecated_at is None:
            self._deprecated_at = now


def _ensure_stage_matches(
    status: VersionStatus, stage: OwnInstructionsValidationStage | None
) -> None:
    if status is VersionStatus.DRAFT:
        if stage is not None:
            raise InvalidValue("a draft has no validation stage")
        return
    if stage is None:
        raise InvalidValue(f"a version {status.value} has a validation stage")
    if (status is VersionStatus.VALIDATED) != stage.is_complete:
        raise InvalidValue("a version is validated exactly when its stage has its signatures")
