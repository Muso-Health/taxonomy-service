"""Validation: required signatures, version authors, the content_owner stage and signatures.

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, UUID

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "taxonomy",
        sa.Column("required_signatures", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_check_constraint(
        "ck_taxonomy_required_signatures_positive", "taxonomy", "required_signatures >= 1"
    )
    op.add_column("taxonomy_version", sa.Column("author_oid", sa.Text(), nullable=True))
    op.create_table(
        "validation_stage",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("taxonomy_version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("team_id", UUID(as_uuid=True), nullable=False),
        sa.Column("countries", ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("required_signatures", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('content_owner')", name="ck_validation_stage_role_known"),
        sa.CheckConstraint(
            "required_signatures >= 1", name="ck_validation_stage_required_signatures_positive"
        ),
        sa.ForeignKeyConstraint(
            ["taxonomy_version_id"],
            ["taxonomy_version.id"],
            name="fk_validation_stage_taxonomy_version_id_taxonomy_version",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_validation_stage"),
        sa.UniqueConstraint("taxonomy_version_id", name="uq_validation_stage_taxonomy_version_id"),
    )
    op.create_table(
        "validation_signature",
        sa.Column("stage_id", UUID(as_uuid=True), nullable=False),
        sa.Column("signer_oid", sa.Text(), nullable=False),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["stage_id"],
            ["validation_stage.id"],
            name="fk_validation_signature_stage_id_validation_stage",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("stage_id", "signer_oid", name="pk_validation_signature"),
    )


def downgrade() -> None:
    op.drop_table("validation_signature")
    op.drop_table("validation_stage")
    op.drop_column("taxonomy_version", "author_oid")
    op.drop_constraint("ck_taxonomy_required_signatures_positive", "taxonomy", type_="check")
    op.drop_column("taxonomy", "required_signatures")
