"""The signer's display name with each signature (for display; the oid stays the identity).

Nullable: signatures recorded before this revision keep no name and read as null.
Downgrade drops the names.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "validation_signature", sa.Column("signer_display_name", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("validation_signature", "signer_display_name")
