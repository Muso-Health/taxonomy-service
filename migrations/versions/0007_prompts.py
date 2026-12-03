"""Prompts, their versions (a text template), validation stages and signatures.

Only new tables: nothing existing changes. Downgrade drops every prompt. The check names are
final (op.f): otherwise the metadata naming convention would prefix them a second time.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "prompt",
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
            "required_signatures >= 1", name=op.f("ck_prompt_required_signatures_positive")
        ),
        sa.PrimaryKeyConstraint("id", name="pk_prompt"),
        sa.UniqueConstraint("key", name="uq_prompt_key"),
    )
    op.create_table(
        "prompt_version",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("prompt_id", UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("author_oid", sa.Text(), nullable=True),
        sa.Column("author_display_name", sa.Text(), nullable=True),
        sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("version >= 1", name=op.f("ck_prompt_version_version_positive")),
        sa.CheckConstraint(
            "status IN ('draft', 'in_validation', 'validated')",
            name=op.f("ck_prompt_version_status_known"),
        ),
        sa.CheckConstraint(
            "(status = 'validated') = (validated_at IS NOT NULL)",
            name=op.f("ck_prompt_version_validated_at_iff_validated"),
        ),
        sa.CheckConstraint(
            "deprecated_at IS NULL OR status = 'validated'",
            name=op.f("ck_prompt_version_deprecated_only_validated"),
        ),
        sa.ForeignKeyConstraint(
            ["prompt_id"],
            ["prompt.id"],
            name="fk_prompt_version_prompt_id_prompt",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_prompt_version"),
        sa.UniqueConstraint("prompt_id", "version", name="uq_prompt_version_prompt_id_version"),
        sa.UniqueConstraint("prompt_id", "id", name="uq_prompt_version_prompt_id_id"),
    )
    op.create_index(
        "uq_prompt_version_one_open",
        "prompt_version",
        ["prompt_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('draft', 'in_validation')"),
    )
    op.create_foreign_key(
        "fk_prompt_active_version",
        "prompt",
        "prompt_version",
        ["id", "active_version_id"],
        ["prompt_id", "id"],
    )
    op.create_table(
        "prompt_validation_stage",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("prompt_version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("team_id", UUID(as_uuid=True), nullable=False),
        sa.Column("required_signatures", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('content_owner')", name=op.f("ck_prompt_validation_stage_role_known")
        ),
        sa.CheckConstraint(
            "required_signatures >= 1",
            name=op.f("ck_prompt_validation_stage_required_signatures_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["prompt_version_id"],
            ["prompt_version.id"],
            name="fk_prompt_validation_stage_prompt_version_id_prompt_version",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_prompt_validation_stage"),
        sa.UniqueConstraint(
            "prompt_version_id", name="uq_prompt_validation_stage_prompt_version_id"
        ),
    )
    op.create_table(
        "prompt_validation_signature",
        sa.Column("stage_id", UUID(as_uuid=True), nullable=False),
        sa.Column("signer_oid", sa.Text(), nullable=False),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signer_display_name", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["stage_id"],
            ["prompt_validation_stage.id"],
            name="fk_prompt_validation_signature_stage_id_prompt_validation_stage",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("stage_id", "signer_oid", name="pk_prompt_validation_signature"),
    )


def downgrade() -> None:
    op.drop_table("prompt_validation_signature")
    op.drop_table("prompt_validation_stage")
    op.drop_constraint("fk_prompt_active_version", "prompt", type_="foreignkey")
    op.drop_index("uq_prompt_version_one_open", table_name="prompt_version")
    op.drop_table("prompt_version")
    op.drop_table("prompt")
