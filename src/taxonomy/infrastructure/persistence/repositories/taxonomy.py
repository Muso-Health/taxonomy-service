import builtins
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, delete, exists, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from taxonomy.domain.errors import SlugAlreadyUsed
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import country_code
from taxonomy.infrastructure.persistence.errors import violated_constraint
from taxonomy.infrastructure.persistence.schema.tables import taxonomy as t
from taxonomy.infrastructure.persistence.schema.tables import taxonomy_country as tc


class SqlTaxonomyRepository:
    def __init__(self, connection: AsyncConnection, *, lock: bool = False) -> None:
        self._conn = connection
        self._lock = lock

    async def add(self, taxonomy: Taxonomy) -> None:
        try:
            await self._conn.execute(
                insert(t).values(
                    id=taxonomy.id,
                    slug=taxonomy.slug,
                    name=taxonomy.name,
                    description=taxonomy.description,
                    content_owner_team_id=taxonomy.content_owner_team_id,
                    active_version_id=taxonomy.active_version_id,
                    created_at=taxonomy.created_at,
                    updated_at=taxonomy.updated_at,
                    required_signatures=taxonomy.required_signatures,
                )
            )
        except IntegrityError as error:
            if violated_constraint(error) == "uq_taxonomy_slug":
                raise SlugAlreadyUsed(taxonomy.slug) from None
            raise
        if taxonomy.countries:
            await self._conn.execute(
                insert(tc),
                [{"taxonomy_id": taxonomy.id, "country": c} for c in sorted(taxonomy.countries)],
            )

    async def save(self, taxonomy: Taxonomy) -> None:
        try:
            await self._conn.execute(
                update(t)
                .where(t.c.id == taxonomy.id)
                .values(
                    slug=taxonomy.slug,
                    name=taxonomy.name,
                    description=taxonomy.description,
                    content_owner_team_id=taxonomy.content_owner_team_id,
                    active_version_id=taxonomy.active_version_id,
                    updated_at=taxonomy.updated_at,
                    required_signatures=taxonomy.required_signatures,
                )
            )
        except IntegrityError as error:
            if violated_constraint(error) == "uq_taxonomy_slug":
                raise SlugAlreadyUsed(taxonomy.slug) from None
            raise
        await self._conn.execute(delete(tc).where(tc.c.taxonomy_id == taxonomy.id))
        if taxonomy.countries:
            await self._conn.execute(
                insert(tc),
                [{"taxonomy_id": taxonomy.id, "country": c} for c in sorted(taxonomy.countries)],
            )

    async def get(self, taxonomy_id: UUID) -> Taxonomy | None:
        query = select(t).where(t.c.id == taxonomy_id)
        if self._lock:
            query = query.with_for_update()
        row = (await self._conn.execute(query)).one_or_none()
        if row is None:
            return None
        return (await self._with_countries([row]))[0]

    async def list(self, *, country: str | None = None, slug: str | None = None) -> list[Taxonomy]:
        query = select(t).order_by(t.c.name, t.c.id)
        if slug is not None:
            query = query.where(t.c.slug == slug)
        if country is not None:
            listed = select(tc.c.taxonomy_id).where(tc.c.taxonomy_id == t.c.id)
            query = query.where(
                or_(
                    ~exists(listed),
                    exists(listed.where(tc.c.country == country_code(country))),
                )
            )
        rows = (await self._conn.execute(query)).all()
        return await self._with_countries(rows)

    async def _with_countries(self, rows: Sequence[Row[Any]]) -> builtins.list[Taxonomy]:
        ids = [row.id for row in rows]
        countries: dict[UUID, set[str]] = {i: set() for i in ids}
        if ids:
            found = await self._conn.execute(
                select(tc.c.taxonomy_id, tc.c.country).where(tc.c.taxonomy_id.in_(ids))
            )
            for taxonomy_id, code in found:
                countries[taxonomy_id].add(code)
        return [
            Taxonomy(
                id=row.id,
                slug=row.slug,
                name=row.name,
                description=row.description,
                countries=frozenset(countries[row.id]),
                content_owner_team_id=row.content_owner_team_id,
                active_version_id=row.active_version_id,
                created_at=row.created_at,
                updated_at=row.updated_at,
                required_signatures=row.required_signatures,
            )
            for row in rows
        ]
