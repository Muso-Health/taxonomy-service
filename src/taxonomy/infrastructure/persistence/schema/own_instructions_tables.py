"""The own instructions tables (migration 0008), the prompt tables' twins.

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

own_instructions = Table(
    "own_instructions",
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
        ["own_instructions_version.own_instructions_id", "own_instructions_version.id"],
        name="fk_own_instructions_active_version",
        use_alter=True,
    ),
)

own_instructions_version = Table(
    "own_instructions_version",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "own_instructions_id",
        UUID(as_uuid=True),
        ForeignKey(
            "own_instructions.id",
            ondelete="CASCADE",
            name="fk_own_instructions_version_own_instructions",
        ),
        nullable=False,
    ),
    Column("version", Integer, nullable=False),
    Column("label", Text, nullable=True),
    Column("status", Text, nullable=False),
    # The entity dictionary, exactly as given; empty while a draft's body is to be written.
    Column("body", Text, nullable=False, server_default=""),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("validated_at", DateTime(timezone=True), nullable=True),
    Column("author_oid", Text, nullable=True),
    Column("author_display_name", Text, nullable=True),
    Column("deprecated_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("own_instructions_id", "version"),
    # The target of the active pointer's composite foreign key.
    UniqueConstraint("own_instructions_id", "id"),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint("status IN ('draft', 'in_validation', 'validated')", name="status_known"),
    CheckConstraint(
        "(status = 'validated') = (validated_at IS NOT NULL)", name="validated_at_iff_validated"
    ),
    CheckConstraint(
        "deprecated_at IS NULL OR status = 'validated'", name="deprecated_only_validated"
    ),
    # At most one open version per resource.
    Index(
        "uq_own_instructions_version_one_open",
        "own_instructions_id",
        unique=True,
        postgresql_where=text(OPEN_STATUSES_SQL),
    ),
)

# The single content_owner stage of a submitted version, with its snapshots.
own_instructions_validation_stage = Table(
    "own_instructions_validation_stage",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column(
        "own_instructions_version_id",
        UUID(as_uuid=True),
        ForeignKey(
            "own_instructions_version.id",
            ondelete="CASCADE",
            name="fk_own_instructions_validation_stage_version",
        ),
        nullable=False,
    ),
    Column("role", Text, nullable=False),
    Column("team_id", UUID(as_uuid=True), nullable=False),
    Column("required_signatures", Integer, nullable=False),
    Column("opened_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint(
        "own_instructions_version_id",
        name="uq_own_instructions_validation_stage_version_id",
    ),
    CheckConstraint("role IN ('content_owner')", name="role_known"),
    CheckConstraint(
        "required_signatures >= 1",
        name=conv("ck_own_instructions_validation_stage_signatures_positive"),
    ),
)

own_instructions_validation_signature = Table(
    "own_instructions_validation_signature",
    metadata,
    Column(
        "stage_id",
        UUID(as_uuid=True),
        ForeignKey(
            "own_instructions_validation_stage.id",
            ondelete="CASCADE",
            name="fk_own_instructions_validation_signature_stage",
        ),
        primary_key=True,
    ),
    # One signature per user and stage.
    Column("signer_oid", Text, primary_key=True),
    Column("signed_at", DateTime(timezone=True), nullable=False),
    # For display only; null when unknown.
    Column("signer_display_name", Text, nullable=True),
)
