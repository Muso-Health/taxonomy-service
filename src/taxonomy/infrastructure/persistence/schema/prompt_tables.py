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

from taxonomy.infrastructure.persistence.schema import metadata
from taxonomy.infrastructure.persistence.schema.tables import OPEN_STATUSES_SQL

prompt = Table(
    "prompt",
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
    # The active version is one of the prompt's own versions.
    ForeignKeyConstraint(
        ["id", "active_version_id"],
        ["prompt_version.prompt_id", "prompt_version.id"],
        name="fk_prompt_active_version",
        use_alter=True,
    ),
)

prompt_version = Table(
    "prompt_version",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "prompt_id",
        UUID(as_uuid=True),
        ForeignKey("prompt.id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("version", Integer, nullable=False),
    Column("label", Text, nullable=True),
    Column("status", Text, nullable=False),
    # The text template, exactly as given; empty while a draft's body is to be written.
    Column("body", Text, nullable=False, server_default=""),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("validated_at", DateTime(timezone=True), nullable=True),
    Column("author_oid", Text, nullable=True),
    Column("author_display_name", Text, nullable=True),
    Column("deprecated_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("prompt_id", "version"),
    # The target of the active pointer's composite foreign key.
    UniqueConstraint("prompt_id", "id"),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint("status IN ('draft', 'in_validation', 'validated')", name="status_known"),
    CheckConstraint(
        "(status = 'validated') = (validated_at IS NOT NULL)", name="validated_at_iff_validated"
    ),
    CheckConstraint(
        "deprecated_at IS NULL OR status = 'validated'", name="deprecated_only_validated"
    ),
    # At most one open version per prompt.
    Index(
        "uq_prompt_version_one_open",
        "prompt_id",
        unique=True,
        postgresql_where=text(OPEN_STATUSES_SQL),
    ),
)

# The single content_owner stage of a submitted version, with its snapshots.
prompt_validation_stage = Table(
    "prompt_validation_stage",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "prompt_version_id",
        UUID(as_uuid=True),
        ForeignKey("prompt_version.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("role", Text, nullable=False),
    Column("team_id", UUID(as_uuid=True), nullable=False),
    Column("required_signatures", Integer, nullable=False),
    Column("opened_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("role IN ('content_owner')", name="role_known"),
    CheckConstraint("required_signatures >= 1", name="required_signatures_positive"),
)

prompt_validation_signature = Table(
    "prompt_validation_signature",
    metadata,
    Column(
        "stage_id",
        UUID(as_uuid=True),
        ForeignKey("prompt_validation_stage.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # One signature per user and stage.
    Column("signer_oid", Text, primary_key=True),
    Column("signed_at", DateTime(timezone=True), nullable=False),
    # For display only; null when unknown.
    Column("signer_display_name", Text, nullable=True),
)
