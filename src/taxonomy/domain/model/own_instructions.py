from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from taxonomy.domain.errors import InvalidValue, VersionNotActivatable
from taxonomy.domain.model.values import required_text, slug


class ActivatableOwnInstructions(Protocol):
    """What activation needs of a version (OwnInstructionsVersion)."""

    @property
    def id(self) -> UUID: ...
    @property
    def own_instructions_id(self) -> UUID: ...
    @property
    def version(self) -> int: ...
    @property
    def is_validated(self) -> bool: ...
    @property
    def is_deprecated(self) -> bool: ...


@dataclass(eq=False, slots=True)
class OwnInstructions:
    """The aggregate root: own instructions (an entity dictionary), global (they apply to
    every country), identified across environments by their key, a slug set at creation.
    Their content lives in their versions (`OwnInstructionsVersion`)."""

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
    ) -> "OwnInstructions":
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

    def set_active(self, version: ActivatableOwnInstructions | None, *, now: datetime) -> None:
        """Points the own instructions at one of their validated, not deprecated versions (a
        promotion or a rollback), or clears the pointer with None."""
        if version is not None:
            if version.own_instructions_id != self.id:
                raise InvalidValue("own instructions activate one of their own versions")
            if not version.is_validated:
                raise VersionNotActivatable(version.version, "not validated")
            if version.is_deprecated:
                raise VersionNotActivatable(version.version, "deprecated")
        self.active_version_id = version.id if version is not None else None
        self.updated_at = now
