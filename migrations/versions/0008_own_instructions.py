"""Own instructions, their versions (an entity dictionary), validation stages and signatures.

Only new tables, the prompt tables' twins: nothing existing changes. Downgrade drops every
own instructions. The check names are final (op.f): otherwise the metadata naming convention
would prefix them a second time. Names the convention would make longer than PostgreSQL's 63
characters are shortened explicitly (the foreign keys, the stage's unique version and its
signatures check).

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "own_instructions",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("content_owner_team_id", UUID(as_uuid=True), nullable=False),
        sa.Column("active_version_id", UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("required_signatures", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint(
            "required_signatures >= 1",
            name=op.f("ck_own_instructions_required_signatures_positive"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_own_instructions"),
        sa.UniqueConstraint("key", name="uq_own_instructions_key"),
    )
    op.create_table(
        "own_instructions_version",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("own_instructions_id", UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("author_oid", sa.Text(), nullable=True),
        sa.Column("author_display_name", sa.Text(), nullable=True),
        sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "version >= 1", name=op.f("ck_own_instructions_version_version_positive")
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'in_validation', 'validated')",
            name=op.f("ck_own_instructions_version_status_known"),
        ),
        sa.CheckConstraint(
            "(status = 'validated') = (validated_at IS NOT NULL)",
            name=op.f("ck_own_instructions_version_validated_at_iff_validated"),
        ),
        sa.CheckConstraint(
            "deprecated_at IS NULL OR status = 'validated'",
            name=op.f("ck_own_instructions_version_deprecated_only_validated"),
        ),
        sa.ForeignKeyConstraint(
            ["own_instructions_id"],
            ["own_instructions.id"],
            name="fk_own_instructions_version_own_instructions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_own_instructions_version"),
        sa.UniqueConstraint(
            "own_instructions_id",
            "version",
            name="uq_own_instructions_version_own_instructions_id_version",
        ),
        sa.UniqueConstraint(
            "own_instructions_id", "id", name="uq_own_instructions_version_own_instructions_id_id"
        ),
    )
    op.create_index(
        "uq_own_instructions_version_one_open",
        "own_instructions_version",
        ["own_instructions_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('draft', 'in_validation')"),
    )
    op.create_foreign_key(
        "fk_own_instructions_active_version",
        "own_instructions",
        "own_instructions_version",
        ["id", "active_version_id"],
        ["own_instructions_id", "id"],
    )
    op.create_table(
        "own_instructions_validation_stage",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("own_instructions_version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("team_id", UUID(as_uuid=True), nullable=False),
        sa.Column("required_signatures", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('content_owner')",
            name=op.f("ck_own_instructions_validation_stage_role_known"),
        ),
        sa.CheckConstraint(
            "required_signatures >= 1",
            name=op.f("ck_own_instructions_validation_stage_signatures_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["own_instructions_version_id"],
            ["own_instructions_version.id"],
            name="fk_own_instructions_validation_stage_version",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_own_instructions_validation_stage"),
        sa.UniqueConstraint(
            "own_instructions_version_id",
            name="uq_own_instructions_validation_stage_version_id",
        ),
    )
    op.create_table(
        "own_instructions_validation_signature",
        sa.Column("stage_id", UUID(as_uuid=True), nullable=False),
        sa.Column("signer_oid", sa.Text(), nullable=False),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signer_display_name", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["stage_id"],
            ["own_instructions_validation_stage.id"],
            name="fk_own_instructions_validation_signature_stage",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "stage_id", "signer_oid", name="pk_own_instructions_validation_signature"
        ),
    )


def downgrade() -> None:
    op.drop_table("own_instructions_validation_signature")
    op.drop_table("own_instructions_validation_stage")
    op.drop_constraint("fk_own_instructions_active_version", "own_instructions", type_="foreignkey")
    op.drop_index("uq_own_instructions_version_one_open", table_name="own_instructions_version")
    op.drop_table("own_instructions_version")
    op.drop_table("own_instructions")
