from datetime import UTC, datetime
from uuid import UUID, uuid4

from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.validation import CONTENT_OWNER, Signature, ValidationStage
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
TEAM = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
AUTHOR = "author-oid"


def unique_slug() -> str:
    """A slug no other test taxonomy has (slugs are unique)."""
    return f"t-{uuid4().hex}"


def a_taxonomy(
    *,
    slug: str = "icd-10",
    countries: frozenset[str] = frozenset({"ML"}),
    required_signatures: int = 1,
) -> Taxonomy:
    return Taxonomy.create(
        id=uuid4(),
        slug=slug,
        name="ICD-10",
        description="Diagnoses",
        countries=countries,
        content_owner_team_id=TEAM,
        required_signatures=required_signatures,
        now=NOW,
    )


def a_stage(*, signed: bool, required: int = 1) -> ValidationStage:
    return ValidationStage(
        id=uuid4(),
        role=CONTENT_OWNER,
        team_id=TEAM,
        countries=frozenset({"ML"}),
        required_signatures=required,
        opened_at=NOW,
        signatures=tuple(Signature(f"signer-{i}", LATER) for i in range(required))
        if signed
        else (),
    )


def a_version(
    taxonomy_id: UUID | None = None,
    *,
    version: int = 1,
    status: VersionStatus = VersionStatus.DRAFT,
    terms: tuple[Term, ...] = (),
) -> TaxonomyVersion:
    """A version in any status; a non-draft one carries a matching validation stage."""
    validation = (
        None if status is VersionStatus.DRAFT else a_stage(signed=status is VersionStatus.VALIDATED)
    )
    return TaxonomyVersion(
        id=uuid4(),
        taxonomy_id=taxonomy_id or uuid4(),
        version=version,
        label=None,
        status=status,
        created_at=NOW,
        validated_at=LATER if status is VersionStatus.VALIDATED else None,
        author_oid=AUTHOR,
        validation=validation,
        terms=terms,
    )


def label(value: str, lang: str = "fr") -> Field:
    return Field(key="label", lang=lang, value=value)
