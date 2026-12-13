import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    AlreadySigned,
    AnalysisProfileSignerNotCovering,
    InvalidProfileReferences,
    InvalidValue,
    VersionAlreadyOpen,
    VersionNotDeprecatable,
    VersionNotEditable,
    VersionNotInValidation,
    VersionNotSubmittable,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.validation import CONTENT_OWNER, ROLES, Signature
from taxonomy.domain.model.values import required_text, slug
from taxonomy.domain.model.version import OPEN_STATUSES, VersionStatus

_DIGEST = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class ProfileReferences:
    """What a profile version runs with, located in THIS environment: a taxonomy version by
    the taxonomy's slug, a prompt version and an own instructions version by their keys.
    Only their shape is checked here (slugs and positive numbers); that they exist and are
    validated is the application's check at submit, which then digests their content."""

    taxonomy_slug: str
    taxonomy_version: int
    prompt_key: str
    prompt_version: int
    own_instructions_key: str
    own_instructions_version: int

    def __post_init__(self) -> None:
        for name in ("taxonomy_slug", "prompt_key", "own_instructions_key"):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise InvalidProfileReferences(f"{name} is required")
            try:
                slug(value)
            except InvalidValue as error:
                raise InvalidProfileReferences(f"{name}: {error}") from None
        for name in ("taxonomy_version", "prompt_version", "own_instructions_version"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise InvalidProfileReferences(f"{name} is a version number, 1 or more")


def profile_references(
    *,
    taxonomy_slug: str,
    taxonomy_version: int,
    prompt_key: str,
    prompt_version: int,
    own_instructions_key: str,
    own_instructions_version: int,
) -> ProfileReferences:
    """The three references, their shape checked (InvalidProfileReferences otherwise)."""
    return ProfileReferences(
        taxonomy_slug=taxonomy_slug,
        taxonomy_version=taxonomy_version,
        prompt_key=prompt_key,
        prompt_version=prompt_version,
        own_instructions_key=own_instructions_key,
        own_instructions_version=own_instructions_version,
    )


def profile_digest_value(value: str) -> str:
    """A digest as stored: 64 lower-case hex digits (a sha256)."""
    if not _DIGEST.match(value):
        raise InvalidValue(f"{value!r} is not a sha256 hex digest")
    return value


@dataclass(frozen=True, slots=True)
class AnalysisProfileValidationStage:
    """The single validation stage of a submitted version (role content_owner). The team and
    required signatures are SNAPSHOTS of the analysis profile at submission. Signatures in signing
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

    def with_signature(self, signature: Signature) -> "AnalysisProfileValidationStage":
        return replace(self, signatures=(*self.signatures, signature))


@dataclass(frozen=True, slots=True)
class AnalysisProfileVersionSummary:
    id: UUID
    analysis_profile_id: UUID
    version: int
    label: str | None
    status: VersionStatus
    references: ProfileReferences | None
    digest: str | None
    created_at: datetime
    validated_at: datetime | None
    author_oid: str | None
    deprecated_at: datetime | None
    author_display_name: str | None


class AnalysisProfileVersion:
    """One numbered version of an analysis profile: its three references and, once
    validated, the digest of their resolved content (its identity across environments).

    Invariants: the number starts at 1; `validated_at` and `digest` are set exactly when
    validated; only a draft is edited. A draft may be opened before its references are set
    (then None); a version past draft always has them. At most one version of a profile is
    open: `next_draft` checks it against the existing versions, the store guarantees it.
    The digest is computed by the application, which resolves the references, and given to
    `submit` and `sign`: the signature completing the stage stores it.

    Validation: `submit` opens the content_owner stage (draft -> in_validation), `sign` adds
    signatures; the one completing the stage validates the version, for good. A draft has no
    stage, a version in validation an incomplete one, a validated version a complete one.
    The status only changes through these methods. A validated version may be deprecated
    (it then cannot become active); never the active one.
    """

    __slots__ = (
        "_deprecated_at",
        "_digest",
        "_references",
        "_status",
        "_validated_at",
        "_validation",
        "analysis_profile_id",
        "author_display_name",
        "author_oid",
        "created_at",
        "id",
        "label",
        "version",
    )

    def __init__(
        self,
        *,
        id: UUID,
        analysis_profile_id: UUID,
        version: int,
        label: str | None,
        status: VersionStatus,
        references: ProfileReferences | None,
        created_at: datetime,
        validated_at: datetime | None,
        digest: str | None = None,
        author_oid: str | None = None,
        validation: AnalysisProfileValidationStage | None = None,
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
        if (status is VersionStatus.VALIDATED) != (digest is not None):
            raise InvalidValue("the digest is set exactly when the version is validated")
        if status is not VersionStatus.DRAFT and references is None:
            raise InvalidProfileReferences("a version past draft has its three references")
        self._references = references
        self._digest = profile_digest_value(digest) if digest is not None else None
        self._deprecated_at = deprecated_at
        self.id = id
        self.analysis_profile_id = analysis_profile_id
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
        analysis_profile_id: UUID,
        now: datetime,
        references: ProfileReferences | None = None,
        label: str | None = None,
        author_oid: str | None = None,
        author_display_name: str | None = None,
    ) -> "AnalysisProfileVersion":
        """`references`: None: to be set."""
        return cls(
            id=id,
            analysis_profile_id=analysis_profile_id,
            version=1,
            label=label,
            status=VersionStatus.DRAFT,
            references=references,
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
        analysis_profile_id: UUID,
        existing: Sequence[AnalysisProfileVersionSummary],
        now: datetime,
        copy_of: "AnalysisProfileVersion | None",
        label: str | None = None,
        author_oid: str | None = None,
        author_display_name: str | None = None,
    ) -> "AnalysisProfileVersion":
        """The next draft: numbered after the highest existing version, refused while one is
        open. `copy_of` (a version of the same resource) gives it its references."""
        cls.ensure_none_open(existing)
        if copy_of is not None and copy_of.analysis_profile_id != analysis_profile_id:
            raise InvalidValue("a draft copies a version of its own resource")
        return cls(
            id=id,
            analysis_profile_id=analysis_profile_id,
            version=max((s.version for s in existing), default=0) + 1,
            label=label,
            status=VersionStatus.DRAFT,
            references=copy_of.references if copy_of is not None else None,
            created_at=now,
            validated_at=None,
            author_oid=author_oid,
            author_display_name=author_display_name,
        )

    @staticmethod
    def ensure_none_open(existing: Sequence[AnalysisProfileVersionSummary]) -> None:
        """A new draft opens only when no version of the resource is open."""
        for summary in existing:
            if summary.status in OPEN_STATUSES:
                raise VersionAlreadyOpen(summary.version, summary.status.value)

    # Reading

    @property
    def status(self) -> VersionStatus:
        return self._status

    @property
    def references(self) -> ProfileReferences | None:
        return self._references

    @property
    def digest(self) -> str | None:
        """The sha256 of the resolved content: set when validated, None before."""
        return self._digest

    @property
    def validated_at(self) -> datetime | None:
        return self._validated_at

    @property
    def validation(self) -> AnalysisProfileValidationStage | None:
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

    def summary(self) -> AnalysisProfileVersionSummary:
        return AnalysisProfileVersionSummary(
            id=self.id,
            analysis_profile_id=self.analysis_profile_id,
            version=self.version,
            label=self.label,
            status=self.status,
            references=self.references,
            digest=self.digest,
            created_at=self.created_at,
            validated_at=self.validated_at,
            author_oid=self.author_oid,
            deprecated_at=self.deprecated_at,
            author_display_name=self.author_display_name,
        )

    # Editing (drafts only)

    def set_references(self, references: ProfileReferences) -> None:
        self._ensure_editable()
        self._references = references

    def _ensure_editable(self) -> None:
        if not self.is_editable:
            raise VersionNotEditable(self.version, self.status.value)

    # Validation

    def submit(
        self,
        *,
        stage_id: UUID,
        analysis_profile: AnalysisProfile,
        now: datetime,
        author_covers: bool,
        digest: str,
    ) -> AnalysisProfileValidationStage:
        """Opens the content_owner stage with a snapshot of the resource's team and required
        signatures; the references must be set. `author_covers`: whether the author covers
        that team; then the author signs at once (which may complete the stage), under the
        name recorded when the draft was opened (None when unknown), whoever submits.
        `digest`: of the references' resolved content, stored if the stage completes."""
        if self._status is not VersionStatus.DRAFT:
            raise VersionNotSubmittable(self.version, self._status.value)
        if analysis_profile.id != self.analysis_profile_id:
            raise InvalidValue("a version is submitted with its own resource")
        if self._references is None:
            raise InvalidProfileReferences("a profile version needs its three references")
        profile_digest_value(digest)
        self._validation = AnalysisProfileValidationStage(
            id=stage_id,
            role=CONTENT_OWNER,
            team_id=analysis_profile.content_owner_team_id,
            required_signatures=analysis_profile.required_signatures,
            opened_at=now,
        )
        self._status = VersionStatus.IN_VALIDATION
        if author_covers and self.author_oid is not None:
            self._add_signature(Signature(self.author_oid, now, self.author_display_name), digest)
        return self._validation

    def sign(
        self,
        *,
        signer_oid: str,
        now: datetime,
        covers: bool,
        digest: str,
        signer_display_name: str | None = None,
    ) -> AnalysisProfileValidationStage:
        """Rules, in order: the version is in validation; the signer covers the stage's team
        (`covers`, asked of the membership port); one signature per user. `digest`: of the
        references' resolved content, stored if this signature completes the stage."""
        stage = self.ensure_signable()
        if not covers:
            raise AnalysisProfileSignerNotCovering(signer_oid)
        if stage.signed_by(signer_oid):
            raise AlreadySigned(signer_oid)
        self._add_signature(Signature(signer_oid, now, signer_display_name), digest)
        assert self._validation is not None
        return self._validation

    def ensure_signable(self) -> AnalysisProfileValidationStage:
        """The open stage; VersionNotInValidation unless the version is in validation."""
        stage = self._validation
        if self._status is not VersionStatus.IN_VALIDATION or stage is None:
            raise VersionNotInValidation(self.version, self._status.value)
        return stage

    def _add_signature(self, signature: Signature, digest: str) -> None:
        assert self._validation is not None
        checked = profile_digest_value(digest)
        self._validation = self._validation.with_signature(signature)
        if self._validation.is_complete:
            self._status = VersionStatus.VALIDATED
            self._validated_at = signature.signed_at
            self._digest = checked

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
    status: VersionStatus, stage: AnalysisProfileValidationStage | None
) -> None:
    if status is VersionStatus.DRAFT:
        if stage is not None:
            raise InvalidValue("a draft has no validation stage")
        return
    if stage is None:
        raise InvalidValue(f"a version {status.value} has a validation stage")
    if (status is VersionStatus.VALIDATED) != stage.is_complete:
        raise InvalidValue("a version is validated exactly when its stage has its signatures")
