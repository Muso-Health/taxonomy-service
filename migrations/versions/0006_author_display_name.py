"""The author's display name on each version, captured when the draft is opened.

The author's automatic signature at submit takes it, whoever submits. Nullable: versions
stored before this revision keep no name and read as null. Downgrade drops the names (the
signatures keep the names they were recorded with).

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("taxonomy_version", sa.Column("author_display_name", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("taxonomy_version", "author_display_name")
