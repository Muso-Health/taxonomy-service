from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from taxonomy.domain.errors import InvalidValue
from taxonomy.domain.model.values import country_code, country_codes, required_text, slug


@dataclass(eq=False, slots=True)
class Taxonomy:
    """The aggregate root: what the taxonomy is and where it applies. Its content lives in its
    versions (`TaxonomyVersion`). `active_version_id` is set by governance only (later)."""

    id: UUID
    slug: str | None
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
        self.slug = slug(self.slug)
        self.name = required_text(self.name, "a name")
        self.description = self.description.strip()
        self.countries = country_codes(self.countries)

    @classmethod
    def create(
        cls,
        *,
        id: UUID,
        slug: str | None,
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

    def applies_to(self, country: str) -> bool:
        """No countries means every country."""
        return not self.countries or country_code(country) in self.countries
