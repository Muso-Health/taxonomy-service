"""Analysis profiles, their versions (three references and a digest), validation stages and
signatures.

Only new tables, the own instructions tables' twins: nothing existing changes. A version's
references (a taxonomy by slug, a prompt and own instructions by key, each with a version
number) are all null on a draft not yet given them, else all set, and set past draft; they
are not foreign keys (the content is resolved and digested by the application at
validation). The digest, a sha256 hex, is set exactly when the version is validated.
Downgrade drops every analysis profile. Check names are final (op.f); names the convention
would make longer than PostgreSQL's 63 characters are given explicitly.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "analysis_profile",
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
            name=op.f("ck_analysis_profile_required_signatures_positive"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_analysis_profile"),
        sa.UniqueConstraint("key", name="uq_analysis_profile_key"),
    )
    op.create_table(
        "analysis_profile_version",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("analysis_profile_id", UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("taxonomy_slug", sa.Text(), nullable=True),
        sa.Column("taxonomy_version", sa.Integer(), nullable=True),
        sa.Column("prompt_key", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Integer(), nullable=True),
        sa.Column("own_instructions_key", sa.Text(), nullable=True),
        sa.Column("own_instructions_version", sa.Integer(), nullable=True),
        sa.Column("digest", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("author_oid", sa.Text(), nullable=True),
        sa.Column("author_display_name", sa.Text(), nullable=True),
        sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "version >= 1", name=op.f("ck_analysis_profile_version_version_positive")
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'in_validation', 'validated')",
            name=op.f("ck_analysis_profile_version_status_known"),
        ),
        sa.CheckConstraint(
            "(status = 'validated') = (validated_at IS NOT NULL)",
            name=op.f("ck_analysis_profile_version_validated_at_iff_validated"),
        ),
        sa.CheckConstraint(
            "deprecated_at IS NULL OR status = 'validated'",
            name=op.f("ck_analysis_profile_version_deprecated_only_validated"),
        ),
        sa.CheckConstraint(
            "(status = 'validated') = (digest IS NOT NULL)",
            name=op.f("ck_analysis_profile_version_digest_iff_validated"),
        ),
        sa.CheckConstraint(
            "digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_analysis_profile_version_digest_sha256_hex")
        ),
        sa.CheckConstraint(
            "num_nulls(taxonomy_slug, taxonomy_version, prompt_key, prompt_version, "
            "own_instructions_key, own_instructions_version) IN (0, 6)",
            name=op.f("ck_analysis_profile_version_references_all_or_none"),
        ),
        sa.CheckConstraint(
            "status = 'draft' OR taxonomy_slug IS NOT NULL",
            name=op.f("ck_analysis_profile_version_references_past_draft"),
        ),
        sa.CheckConstraint(
            "taxonomy_version >= 1 AND prompt_version >= 1 AND own_instructions_version >= 1",
            name=op.f("ck_analysis_profile_version_reference_versions_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["analysis_profile_id"],
            ["analysis_profile.id"],
            name="fk_analysis_profile_version_analysis_profile",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_analysis_profile_version"),
        sa.UniqueConstraint(
            "analysis_profile_id",
            "version",
            name="uq_analysis_profile_version_analysis_profile_id_version",
        ),
        sa.UniqueConstraint(
            "analysis_profile_id", "id", name="uq_analysis_profile_version_analysis_profile_id_id"
        ),
    )
    op.create_index(
        "uq_analysis_profile_version_one_open",
        "analysis_profile_version",
        ["analysis_profile_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('draft', 'in_validation')"),
    )
    op.create_foreign_key(
        "fk_analysis_profile_active_version",
        "analysis_profile",
        "analysis_profile_version",
        ["id", "active_version_id"],
        ["analysis_profile_id", "id"],
    )
    op.create_table(
        "analysis_profile_validation_stage",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("analysis_profile_version_id", UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("team_id", UUID(as_uuid=True), nullable=False),
        sa.Column("required_signatures", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('content_owner')",
            name=op.f("ck_analysis_profile_validation_stage_role_known"),
        ),
        sa.CheckConstraint(
            "required_signatures >= 1",
            name=op.f("ck_analysis_profile_validation_stage_signatures_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["analysis_profile_version_id"],
            ["analysis_profile_version.id"],
            name="fk_analysis_profile_validation_stage_version",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_analysis_profile_validation_stage"),
        sa.UniqueConstraint(
            "analysis_profile_version_id",
            name="uq_analysis_profile_validation_stage_version_id",
        ),
    )
    op.create_table(
        "analysis_profile_validation_signature",
        sa.Column("stage_id", UUID(as_uuid=True), nullable=False),
        sa.Column("signer_oid", sa.Text(), nullable=False),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signer_display_name", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["stage_id"],
            ["analysis_profile_validation_stage.id"],
            name="fk_analysis_profile_validation_signature_stage",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "stage_id", "signer_oid", name="pk_analysis_profile_validation_signature"
        ),
    )


def downgrade() -> None:
    op.drop_table("analysis_profile_validation_signature")
    op.drop_table("analysis_profile_validation_stage")
    op.drop_constraint("fk_analysis_profile_active_version", "analysis_profile", type_="foreignkey")
    op.drop_index("uq_analysis_profile_version_one_open", table_name="analysis_profile_version")
    op.drop_table("analysis_profile_version")
    op.drop_table("analysis_profile")
