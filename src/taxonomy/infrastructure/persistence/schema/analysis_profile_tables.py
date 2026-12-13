"""The analysis profile tables (migration 0010), the own instructions tables' twins; a
version holds three references (all set, or none on a draft) and the digest of their
resolved content (set exactly when validated). The references locate content in THIS
environment: no foreign key, they name other resources by slug or key and number.

Where the naming convention would give a name longer than PostgreSQL's 63 characters, the
constraint is named explicitly (conv: taken as final, never prefixed again)."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql.elements import conv

from taxonomy.infrastructure.persistence.schema import metadata
from taxonomy.infrastructure.persistence.schema.tables import OPEN_STATUSES_SQL

REFERENCE_COLUMNS = (
    "taxonomy_slug",
    "taxonomy_version",
    "prompt_key",
    "prompt_version",
    "own_instructions_key",
    "own_instructions_version",
)
REFERENCES_ALL_OR_NONE = "num_nulls({}) IN (0, 6)".format(", ".join(REFERENCE_COLUMNS))

analysis_profile = Table(
    "analysis_profile",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("key", Text, nullable=False, unique=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    Column("content_owner_team_id", UUID(as_uuid=True), nullable=False),
    Column("active_version_id", UUID(as_uuid=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("required_signatures", Integer, nullable=False, server_default=text("1")),
    CheckConstraint("required_signatures >= 1", name="required_signatures_positive"),
    # The active version is one of the resource's own versions.
    ForeignKeyConstraint(
        ["id", "active_version_id"],
        ["analysis_profile_version.analysis_profile_id", "analysis_profile_version.id"],
        name="fk_analysis_profile_active_version",
        use_alter=True,
    ),
)

analysis_profile_version = Table(
    "analysis_profile_version",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "analysis_profile_id",
        UUID(as_uuid=True),
        ForeignKey(
            "analysis_profile.id",
            ondelete="CASCADE",
            name="fk_analysis_profile_version_analysis_profile",
        ),
        nullable=False,
    ),
    Column("version", Integer, nullable=False),
    Column("label", Text, nullable=True),
    Column("status", Text, nullable=False),
    # The three references: all null on a draft not yet given them, else all set.
    Column("taxonomy_slug", Text, nullable=True),
    Column("taxonomy_version", Integer, nullable=True),
    Column("prompt_key", Text, nullable=True),
    Column("prompt_version", Integer, nullable=True),
    Column("own_instructions_key", Text, nullable=True),
    Column("own_instructions_version", Integer, nullable=True),
    # sha256 hex of the resolved content: the identity across environments, once validated.
    Column("digest", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("validated_at", DateTime(timezone=True), nullable=True),
    Column("author_oid", Text, nullable=True),
    Column("author_display_name", Text, nullable=True),
    Column("deprecated_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("analysis_profile_id", "version"),
    # The target of the active pointer's composite foreign key.
    UniqueConstraint("analysis_profile_id", "id"),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint("status IN ('draft', 'in_validation', 'validated')", name="status_known"),
    CheckConstraint(
        "(status = 'validated') = (validated_at IS NOT NULL)", name="validated_at_iff_validated"
    ),
    CheckConstraint(
        "deprecated_at IS NULL OR status = 'validated'", name="deprecated_only_validated"
    ),
    CheckConstraint("(status = 'validated') = (digest IS NOT NULL)", name="digest_iff_validated"),
    CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="digest_sha256_hex"),
    CheckConstraint(REFERENCES_ALL_OR_NONE, name="references_all_or_none"),
    CheckConstraint("status = 'draft' OR taxonomy_slug IS NOT NULL", name="references_past_draft"),
    CheckConstraint(
        "taxonomy_version >= 1 AND prompt_version >= 1 AND own_instructions_version >= 1",
        name="reference_versions_positive",
    ),
    # At most one open version per resource.
    Index(
        "uq_analysis_profile_version_one_open",
        "analysis_profile_id",
        unique=True,
        postgresql_where=text(OPEN_STATUSES_SQL),
    ),
)

# The single content_owner stage of a submitted version, with its snapshots.
analysis_profile_validation_stage = Table(
    "analysis_profile_validation_stage",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "analysis_profile_version_id",
        UUID(as_uuid=True),
        ForeignKey(
            "analysis_profile_version.id",
            ondelete="CASCADE",
            name="fk_analysis_profile_validation_stage_version",
        ),
        nullable=False,
    ),
    Column("role", Text, nullable=False),
    Column("team_id", UUID(as_uuid=True), nullable=False),
    Column("required_signatures", Integer, nullable=False),
    Column("opened_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint(
        "analysis_profile_version_id",
        name="uq_analysis_profile_validation_stage_version_id",
    ),
    CheckConstraint("role IN ('content_owner')", name="role_known"),
    CheckConstraint(
        "required_signatures >= 1",
        name=conv("ck_analysis_profile_validation_stage_signatures_positive"),
    ),
)

analysis_profile_validation_signature = Table(
    "analysis_profile_validation_signature",
    metadata,
    Column(
        "stage_id",
        UUID(as_uuid=True),
        ForeignKey(
            "analysis_profile_validation_stage.id",
            ondelete="CASCADE",
            name="fk_analysis_profile_validation_signature_stage",
        ),
        primary_key=True,
    ),
    # One signature per user and stage.
    Column("signer_oid", Text, primary_key=True),
    Column("signed_at", DateTime(timezone=True), nullable=False),
    # For display only; null when unknown.
    Column("signer_display_name", Text, nullable=True),
)
