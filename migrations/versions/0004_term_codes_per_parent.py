"""Term codes unique among siblings (same parent), no longer across the whole version.

One deferrable EXCLUDE constraint covers both cases: NULLs are distinct in a plain UNIQUE
(PostgreSQL 14 has no NULLS NOT DISTINCT), so the root parent is compared as the nil UUID,
never a term id (ids are uuid4). Deferrable like the constraint it replaces: one save may
swap codes or move a code between parents.

Upgrade: the existing codes are unique per version, hence per parent; nothing to rewrite.
Downgrade: refused by the database if a version holds one code under two parents.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("uq_term_taxonomy_version_id_code", "term", type_="unique")
    op.execute(
        "ALTER TABLE term ADD CONSTRAINT ex_term_sibling_code EXCLUDE USING btree ("
        "taxonomy_version_id WITH =, "
        "(coalesce(parent_id, '00000000-0000-0000-0000-000000000000'::uuid)) WITH =, "
        "code WITH =) DEFERRABLE INITIALLY IMMEDIATE"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE term DROP CONSTRAINT ex_term_sibling_code")
    op.create_unique_constraint(
        "uq_term_taxonomy_version_id_code",
        "term",
        ["taxonomy_version_id", "code"],
        deferrable=True,
        initially="IMMEDIATE",
    )
