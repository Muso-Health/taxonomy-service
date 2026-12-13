from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from taxonomy.domain.errors import InvalidValue, VersionNotActivatable
from taxonomy.domain.model.values import required_text, slug


class ActivatableAnalysisProfile(Protocol):
    """What activation needs of a version (AnalysisProfileVersion)."""

    @property
    def id(self) -> UUID: ...
    @property
    def analysis_profile_id(self) -> UUID: ...
    @property
    def version(self) -> int: ...
    @property
    def is_validated(self) -> bool: ...
    @property
    def is_deprecated(self) -> bool: ...


@dataclass(eq=False, slots=True)
class AnalysisProfile:
    """The aggregate root: an analysis profile, what the semantic analyser runs with (one
    taxonomy version, one prompt version, one own instructions version), global, identified
    across environments by its key, a slug set at creation. Its content lives in its versions
    (`AnalysisProfileVersion`): their references, and once validated the digest of the
    resolved content."""

    id: UUID
    key: str
    name: str
    description: str
    content_owner_team_id: UUID
    active_version_id: UUID | None
    created_at: datetime
    updated_at: datetime
    # Signatures the content_owner stage needs to validate a version (snapshotted on submit).
    required_signatures: int = 1

    def __post_init__(self) -> None:
        if self.required_signatures < 1:
            raise InvalidValue("at least one signature is required")
        slug(self.key)
        self.name = required_text(self.name, "a name")
        self.description = self.description.strip()

    @classmethod
    def create(
        cls,
        *,
        id: UUID,
        key: str,
        name: str,
        description: str,
        content_owner_team_id: UUID,
        now: datetime,
        required_signatures: int = 1,
    ) -> "AnalysisProfile":
        return cls(
            id=id,
            key=key,
            name=name,
            description=description,
            content_owner_team_id=content_owner_team_id,
            active_version_id=None,
            created_at=now,
            updated_at=now,
            required_signatures=required_signatures,
        )

    def set_active(self, version: ActivatableAnalysisProfile | None, *, now: datetime) -> None:
        """Points the profile at one of its validated, not deprecated versions (a promotion or
        a rollback), or clears the pointer with None."""
        if version is not None:
            if version.analysis_profile_id != self.id:
                raise InvalidValue("a profile activates one of its own versions")
            if not version.is_validated:
                raise VersionNotActivatable(version.version, "not validated")
            if version.is_deprecated:
                raise VersionNotActivatable(version.version, "deprecated")
        self.active_version_id = version.id if version is not None else None
        self.updated_at = now
