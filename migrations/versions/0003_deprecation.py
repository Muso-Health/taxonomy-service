"""Deprecated validated versions.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "taxonomy_version", sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "ck_taxonomy_version_deprecated_only_validated",
        "taxonomy_version",
        "deprecated_at IS NULL OR status = 'validated'",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_taxonomy_version_deprecated_only_validated", "taxonomy_version", type_="check"
    )
    op.drop_column("taxonomy_version", "deprecated_at")
