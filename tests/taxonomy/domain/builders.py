from datetime import UTC, datetime
from uuid import UUID, uuid4

from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
TEAM = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def a_taxonomy(
    *, slug: str | None = "icd-10", countries: frozenset[str] = frozenset({"ML"})
) -> Taxonomy:
    return Taxonomy.create(
        id=uuid4(),
        slug=slug,
        name="ICD-10",
        description="Diagnoses",
        countries=countries,
        content_owner_team_id=TEAM,
        now=NOW,
    )


def a_version(
    taxonomy_id: UUID | None = None,
    *,
    version: int = 1,
    status: VersionStatus = VersionStatus.DRAFT,
    terms: tuple[Term, ...] = (),
) -> TaxonomyVersion:
    return TaxonomyVersion(
        id=uuid4(),
        taxonomy_id=taxonomy_id or uuid4(),
        version=version,
        label=None,
        status=status,
        created_at=NOW,
        validated_at=LATER if status is VersionStatus.VALIDATED else None,
        terms=terms,
    )


def label(value: str, lang: str = "fr") -> Field:
    return Field(key="label", lang=lang, value=value)
