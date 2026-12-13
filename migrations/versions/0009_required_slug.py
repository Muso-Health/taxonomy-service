"""A taxonomy's slug becomes its required, stable handle across environments.

Every taxonomy without a slug gets one derived from its name: lower-cased, whitespace runs
joined by single hyphens, then checked by the domain's slug rule (`values.slug`). Nothing else
is transliterated or dropped: a name that does not yield a valid slug, or a derived slug that
another taxonomy already has (or that two names yield), fails the upgrade with every problem
listed, before anything is written. Then the column is NOT NULL. Downgrade only allows a
missing slug again: the slugs stay.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from taxonomy.domain.errors import InvalidValue
from taxonomy.domain.model.values import slug

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def derived_slug(name: str) -> str:
    return "-".join(name.lower().split())


def upgrade() -> None:
    conn = op.get_bind()
    taken = {
        row.slug: row.name
        for row in conn.execute(sa.text("SELECT slug, name FROM taxonomy WHERE slug IS NOT NULL"))
    }
    missing = conn.execute(
        sa.text("SELECT id, name FROM taxonomy WHERE slug IS NULL ORDER BY name, id")
    ).all()
    backfill: dict[str, object] = {}
    problems: list[str] = []
    for row in missing:
        candidate = derived_slug(row.name)
        try:
            slug(candidate)
        except InvalidValue:
            problems.append(f"the name {row.name!r} gives {candidate!r}, which is not a slug")
            continue
        if candidate in taken:
            owner = taken[candidate]
            problems.append(f"the name {row.name!r} gives {candidate!r}, already {owner!r}'s slug")
            continue
        taken[candidate] = row.name
        backfill[candidate] = row.id
    if problems:
        raise RuntimeError(
            "0009 cannot give every taxonomy a slug; set these slugs by hand first, nothing was "
            "changed: " + "; ".join(problems)
        )
    for value, taxonomy_id in backfill.items():
        conn.execute(
            sa.text("UPDATE taxonomy SET slug = :slug WHERE id = :id"),
            {"slug": value, "id": taxonomy_id},
        )
    op.alter_column("taxonomy", "slug", existing_type=sa.Text(), nullable=False)


def downgrade() -> None:
    op.alter_column("taxonomy", "slug", existing_type=sa.Text(), nullable=True)
