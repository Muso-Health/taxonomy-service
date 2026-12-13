from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from taxonomy.domain.errors import InvalidValue, ValidationInProgress, VersionNotActivatable
from taxonomy.domain.model.values import (
    UNSET,
    Unset,
    country_code,
    country_codes,
    required_slug,
    required_text,
)


class Activatable(Protocol):
    """What activation needs of a version (TaxonomyVersion)."""

    @property
    def id(self) -> UUID: ...
    @property
    def taxonomy_id(self) -> UUID: ...
    @property
    def version(self) -> int: ...
    @property
    def is_validated(self) -> bool: ...
    @property
    def is_deprecated(self) -> bool: ...


@dataclass(eq=False, slots=True)
class Taxonomy:
    """The aggregate root: what the taxonomy is and where it applies. Its content lives in its
    versions (`TaxonomyVersion`). `active_version_id` is set by governance only (later).
    `slug`: the stable handle across environments, required and set once, at creation
    (`revise` cannot change it)."""

    id: UUID
    slug: str
    name: str
    description: str
    countries: frozenset[str]
    content_owner_team_id: UUID
    active_version_id: UUID | None
    created_at: datetime
    updated_at: datetime
    # Signatures the content_owner stage needs to validate a version (snapshotted on submit).
    required_signatures: int = 1

    def __post_init__(self) -> None:
        if self.required_signatures < 1:
            raise InvalidValue("at least one signature is required")
        self.slug = required_slug(self.slug)
        self.name = required_text(self.name, "a name")
        self.description = self.description.strip()
        self.countries = country_codes(self.countries)

    @classmethod
    def create(
        cls,
        *,
        id: UUID,
        slug: str,
        name: str,
        description: str,
        countries: frozenset[str],
        content_owner_team_id: UUID,
        now: datetime,
        required_signatures: int = 1,
    ) -> "Taxonomy":
        return cls(
            id=id,
            slug=slug,
            name=name,
            description=description,
            countries=countries,
            content_owner_team_id=content_owner_team_id,
            active_version_id=None,
            created_at=now,
            updated_at=now,
            required_signatures=required_signatures,
        )

    def revise(
        self,
        *,
        now: datetime,
        validation_in_progress: bool,
        name: str | Unset = UNSET,
        description: str | Unset = UNSET,
        countries: Iterable[str] | Unset = UNSET,
        content_owner_team_id: UUID | Unset = UNSET,
        required_signatures: int | Unset = UNSET,
    ) -> None:
        """Changes what is given, all or nothing; never the slug. While a version of the
        taxonomy is in validation its stage holds a snapshot of the team and countries: they
        cannot change (no re-pointing in v1)."""
        changes: dict[str, object] = {
            key: value
            for key, value in {
                "name": name,
                "description": description,
                "countries": countries,
                "content_owner_team_id": content_owner_team_id,
                "required_signatures": required_signatures,
            }.items()
            if not isinstance(value, Unset)
        }
        revised = replace(self, **changes, updated_at=now)  # type: ignore[arg-type]
        moves_owner = (
            revised.content_owner_team_id != self.content_owner_team_id
            or revised.countries != self.countries
        )
        if validation_in_progress and moves_owner:
            raise ValidationInProgress()
        for field in ("name", "description", "countries", "content_owner_team_id"):
            setattr(self, field, getattr(revised, field))
        self.required_signatures = revised.required_signatures
        self.updated_at = now

    def set_active(self, version: Activatable | None, *, now: datetime) -> None:
        """Points the taxonomy at one of its validated, not deprecated versions (a promotion
        or a rollback), or clears the pointer with None."""
        if version is not None:
            if version.taxonomy_id != self.id:
                raise InvalidValue("a taxonomy activates one of its own versions")
            if not version.is_validated:
                raise VersionNotActivatable(version.version, "not validated")
            if version.is_deprecated:
                raise VersionNotActivatable(version.version, "deprecated")
        self.active_version_id = version.id if version is not None else None
        self.updated_at = now

    def applies_to(self, country: str) -> bool:
        """No countries means every country."""
        return not self.countries or country_code(country) in self.countries
