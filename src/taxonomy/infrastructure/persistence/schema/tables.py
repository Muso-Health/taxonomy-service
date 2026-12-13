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
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID, ExcludeConstraint

from taxonomy.infrastructure.persistence.schema import metadata

OPEN_STATUSES_SQL = "status IN ('draft', 'in_validation')"
# The sibling-code rule of the term table (migration 0004).
SIBLING_CODE = "ex_term_sibling_code"
ROOT_PARENT = "00000000-0000-0000-0000-000000000000"

taxonomy = Table(
    "taxonomy",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # The stable handle across environments: required, set once at creation (0009).
    Column("slug", Text, nullable=False, unique=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    Column("content_owner_team_id", UUID(as_uuid=True), nullable=False),
    Column("active_version_id", UUID(as_uuid=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("required_signatures", Integer, nullable=False, server_default=text("1")),
    CheckConstraint("required_signatures >= 1", name="required_signatures_positive"),
    # The active version is one of the taxonomy's own versions.
    ForeignKeyConstraint(
        ["id", "active_version_id"],
        ["taxonomy_version.taxonomy_id", "taxonomy_version.id"],
        name="fk_taxonomy_active_version",
        use_alter=True,
    ),
)

taxonomy_country = Table(
    "taxonomy_country",
    metadata,
    Column(
        "taxonomy_id",
        UUID(as_uuid=True),
        ForeignKey("taxonomy.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("country", Text, primary_key=True),
    CheckConstraint("country ~ '^[A-Z]{2}$'", name="alpha_2"),
    Index("ix_taxonomy_country_country", "country"),
)

taxonomy_version = Table(
    "taxonomy_version",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "taxonomy_id",
        UUID(as_uuid=True),
        ForeignKey("taxonomy.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("version", Integer, nullable=False),
    Column("label", Text, nullable=True),
    Column("status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("validated_at", DateTime(timezone=True), nullable=True),
    # Who opened the draft (Entra oid); null only for versions stored before authorship.
    Column("author_oid", Text, nullable=True),
    Column("deprecated_at", DateTime(timezone=True), nullable=True),
    # The author's name when opening the draft, for display; null when unknown (and for
    # versions stored before 0006).
    Column("author_display_name", Text, nullable=True),
    UniqueConstraint("taxonomy_id", "version"),
    # The target of the composite foreign keys keeping references inside one taxonomy.
    UniqueConstraint("taxonomy_id", "id"),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint("status IN ('draft', 'in_validation', 'validated')", name="status_known"),
    CheckConstraint(
        "(status = 'validated') = (validated_at IS NOT NULL)", name="validated_at_iff_validated"
    ),
    CheckConstraint(
        "deprecated_at IS NULL OR status = 'validated'", name="deprecated_only_validated"
    ),
    # At most one open version per taxonomy.
    Index(
        "uq_taxonomy_version_one_open",
        "taxonomy_id",
        unique=True,
        postgresql_where=text(OPEN_STATUSES_SQL),
    ),
)

term = Table(
    "term",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "taxonomy_version_id",
        UUID(as_uuid=True),
        ForeignKey("taxonomy_version.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("parent_id", UUID(as_uuid=True), nullable=True),
    Column("code", Text, nullable=False),
    Column("position", Integer, nullable=False),
    # [{"key": ..., "lang": ... | null, "value": ...}, ...]
    Column("fields", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    # A code is unique among siblings (the roots included: a NULL parent compares as the nil
    # UUID). Deferrable so one save may swap or move codes; checked before the save returns.
    ExcludeConstraint(
        (Column("taxonomy_version_id"), "="),
        (text(f"coalesce(parent_id, '{ROOT_PARENT}'::uuid)"), "="),
        (Column("code"), "="),
        name=SIBLING_CODE,
        using="btree",
        deferrable=True,
        initially="IMMEDIATE",
    ),
    UniqueConstraint("taxonomy_version_id", "id"),
    # A parent is a term of the same version; removing it removes its subtree.
    ForeignKeyConstraint(
        ["taxonomy_version_id", "parent_id"],
        ["term.taxonomy_version_id", "term.id"],
        name="fk_term_parent",
        ondelete="CASCADE",
    ),
    CheckConstraint("position >= 0", name="position_not_negative"),
    CheckConstraint("jsonb_typeof(fields) = 'array'", name="fields_array"),
    Index("ix_term_parent", "taxonomy_version_id", "parent_id"),
)

# The single content_owner stage of a submitted version, with its snapshots.
validation_stage = Table(
    "validation_stage",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "taxonomy_version_id",
        UUID(as_uuid=True),
        ForeignKey("taxonomy_version.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("role", Text, nullable=False),
    Column("team_id", UUID(as_uuid=True), nullable=False),
    Column("countries", ARRAY(Text), nullable=False, server_default=text("'{}'")),
    Column("required_signatures", Integer, nullable=False),
    Column("opened_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("role IN ('content_owner')", name="role_known"),
    CheckConstraint("required_signatures >= 1", name="required_signatures_positive"),
)

validation_signature = Table(
    "validation_signature",
    metadata,
    Column(
        "stage_id",
        UUID(as_uuid=True),
        ForeignKey("validation_stage.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # One signature per user and stage.
    Column("signer_oid", Text, primary_key=True),
    Column("signed_at", DateTime(timezone=True), nullable=False),
    # For display only; null when unknown (and for signatures recorded before 0005).
    Column("signer_display_name", Text, nullable=True),
)
