"""Taxonomies, their countries, versions and term trees.

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "taxonomy",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("slug", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("content_owner_team_id", UUID(as_uuid=True), nullable=False),
        sa.Column("active_version_id", UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_taxonomy"),
        sa.UniqueConstraint("slug", name="uq_taxonomy_slug"),
    )
    op.create_table(
        "taxonomy_country",
        sa.Column("taxonomy_id", UUID(as_uuid=True), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
        sa.CheckConstraint("country ~ '^[A-Z]{2}$'", name="ck_taxonomy_country_alpha_2"),
        sa.ForeignKeyConstraint(
            ["taxonomy_id"],
            ["taxonomy.id"],
            name="fk_taxonomy_country_taxonomy_id_taxonomy",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("taxonomy_id", "country", name="pk_taxonomy_country"),
    )
    op.create_index("ix_taxonomy_country_country", "taxonomy_country", ["country"])
    op.create_table(
        "taxonomy_version",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("taxonomy_id", UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("version >= 1", name="ck_taxonomy_version_version_positive"),
        sa.CheckConstraint(
            "status IN ('draft', 'in_validation', 'validated')",
            name="ck_taxonomy_version_status_known",
        ),
        sa.CheckConstraint(
            "(status = 'validated') = (validated_at IS NOT NULL)",
            name="ck_taxonomy_version_validated_at_iff_validated",
        ),
        sa.ForeignKeyConstraint(
            ["taxonomy_id"],
            ["taxonomy.id"],
            name="fk_taxonomy_version_taxonomy_id_taxonomy",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_taxonomy_version"),
        sa.UniqueConstraint(
            "taxonomy_id", "version", name="uq_taxonomy_version_taxonomy_id_version"
        ),
        sa.UniqueConstraint("taxonomy_id", "id", name="uq_taxonomy_version_taxonomy_id_id"),
    )
    op.create_index(
        "uq_taxonomy_version_one_open",
        "taxonomy_version",
        ["taxonomy_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('draft', 'in_validation')"),
    )
    op.create_foreign_key(
        "fk_taxonomy_active_version",
        "taxonomy",
        "taxonomy_version",
        ["id", "active_version_id"],
        ["taxonomy_id", "id"],
    )
    op.create_table(
        "term",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("taxonomy_version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("parent_id", UUID(as_uuid=True), nullable=True),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("fields", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.CheckConstraint("position >= 0", name="ck_term_position_not_negative"),
        sa.CheckConstraint("jsonb_typeof(fields) = 'array'", name="ck_term_fields_array"),
        sa.ForeignKeyConstraint(
            ["taxonomy_version_id"],
            ["taxonomy_version.id"],
            name="fk_term_taxonomy_version_id_taxonomy_version",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["taxonomy_version_id", "parent_id"],
            ["term.taxonomy_version_id", "term.id"],
            name="fk_term_parent",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_term"),
        sa.UniqueConstraint(
            "taxonomy_version_id",
            "code",
            name="uq_term_taxonomy_version_id_code",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.UniqueConstraint("taxonomy_version_id", "id", name="uq_term_taxonomy_version_id_id"),
    )
    op.create_index("ix_term_parent", "term", ["taxonomy_version_id", "parent_id"])


def downgrade() -> None:
    op.drop_index("ix_term_parent", table_name="term")
    op.drop_table("term")
    op.drop_constraint("fk_taxonomy_active_version", "taxonomy", type_="foreignkey")
    op.drop_index("uq_taxonomy_version_one_open", table_name="taxonomy_version")
    op.drop_table("taxonomy_version")
    op.drop_index("ix_taxonomy_country_country", table_name="taxonomy_country")
    op.drop_table("taxonomy_country")
    op.drop_table("taxonomy")
