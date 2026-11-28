from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import Row, delete, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from taxonomy.domain.errors import DuplicateTermCode, DuplicateVersion, VersionAlreadyOpen
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus, VersionSummary
from taxonomy.infrastructure.persistence.errors import violated_constraint
from taxonomy.infrastructure.persistence.schema.tables import taxonomy_version as tv
from taxonomy.infrastructure.persistence.schema.tables import term as tm

_CODE_UNIQUE = "uq_term_taxonomy_version_id_code"


def fields_to_json(fields: tuple[Field, ...]) -> list[dict[str, str | None]]:
    return [{"key": f.key, "lang": f.lang, "value": f.value} for f in fields]


def fields_from_json(raw: list[Mapping[str, Any]]) -> tuple[Field, ...]:
    return tuple(Field(key=f["key"], lang=f.get("lang"), value=f["value"]) for f in raw)


def _term_row(version_id: UUID, term: Term) -> dict[str, Any]:
    return {
        "id": term.id,
        "taxonomy_version_id": version_id,
        "parent_id": term.parent_id,
        "code": term.code,
        "position": term.position,
        "fields": fields_to_json(term.fields),
    }


def _term(row: Row[Any]) -> Term:
    return Term(
        id=row.id,
        parent_id=row.parent_id,
        code=row.code,
        position=row.position,
        fields=fields_from_json(row.fields),
    )


def _summary(row: Row[Any]) -> VersionSummary:
    return VersionSummary(
        id=row.id,
        taxonomy_id=row.taxonomy_id,
        version=row.version,
        label=row.label,
        status=VersionStatus(row.status),
        created_at=row.created_at,
        validated_at=row.validated_at,
    )


class SqlTaxonomyVersionRepository:
    def __init__(self, connection: AsyncConnection, *, lock: bool = False) -> None:
        self._conn = connection
        self._lock = lock

    async def add(self, version: TaxonomyVersion) -> None:
        try:
            await self._conn.execute(
                insert(tv).values(
                    id=version.id,
                    taxonomy_id=version.taxonomy_id,
                    version=version.version,
                    label=version.label,
                    status=version.status.value,
                    created_at=version.created_at,
                    validated_at=version.validated_at,
                )
            )
        except IntegrityError as error:
            match violated_constraint(error):
                case "uq_taxonomy_version_one_open":
                    raise VersionAlreadyOpen() from None
                case "uq_taxonomy_version_taxonomy_id_version":
                    raise DuplicateVersion(version.version) from None
            raise
        terms = version.terms  # depth first: every parent before its children
        if terms:
            await self._conn.execute(insert(tm), [_term_row(version.id, t) for t in terms])

    async def get(self, taxonomy_id: UUID, version: int) -> TaxonomyVersion | None:
        return await self._load(tv.c.taxonomy_id == taxonomy_id, tv.c.version == version)

    async def get_by_id(self, version_id: UUID) -> TaxonomyVersion | None:
        return await self._load(tv.c.id == version_id)

    async def summaries(self, taxonomy_id: UUID) -> list[VersionSummary]:
        rows = await self._conn.execute(
            select(tv).where(tv.c.taxonomy_id == taxonomy_id).order_by(tv.c.version)
        )
        return [_summary(row) for row in rows]

    async def save(self, version: TaxonomyVersion) -> None:
        """Writes the difference between the stored tree and the version's: inserts (parents
        first), updates, then deletes (cascading to the stored subtree). Code uniqueness is
        deferred inside the save, so codes may move between terms, and checked before it
        returns."""
        await self._conn.execute(
            update(tv)
            .where(tv.c.id == version.id)
            .values(
                label=version.label,
                status=version.status.value,
                validated_at=version.validated_at,
            )
        )
        stored_rows = await self._conn.execute(
            select(tm).where(tm.c.taxonomy_version_id == version.id)
        )
        stored = {row.id: _term(row) for row in stored_rows}
        wanted = version.terms
        wanted_ids = {term.id for term in wanted}
        added = [t for t in wanted if t.id not in stored]
        changed = [t for t in wanted if t.id in stored and stored[t.id] != t]
        removed = [term_id for term_id in stored if term_id not in wanted_ids]
        await self._conn.execute(text(f"SET CONSTRAINTS {_CODE_UNIQUE} DEFERRED"))
        try:
            if added:
                await self._conn.execute(insert(tm), [_term_row(version.id, t) for t in added])
            for term in changed:
                await self._conn.execute(
                    update(tm)
                    .where(tm.c.id == term.id)
                    .values(
                        parent_id=term.parent_id,
                        code=term.code,
                        position=term.position,
                        fields=fields_to_json(term.fields),
                    )
                )
            if removed:
                await self._conn.execute(delete(tm).where(tm.c.id.in_(removed)))
            await self._conn.execute(text(f"SET CONSTRAINTS {_CODE_UNIQUE} IMMEDIATE"))
        except IntegrityError as error:
            if violated_constraint(error) == _CODE_UNIQUE:
                raise DuplicateTermCode() from None
            raise

    async def _load(self, *conditions: Any) -> TaxonomyVersion | None:
        query = select(tv).where(*conditions)
        if self._lock:
            query = query.with_for_update()
        row = (await self._conn.execute(query)).one_or_none()
        if row is None:
            return None
        terms = await self._conn.execute(select(tm).where(tm.c.taxonomy_version_id == row.id))
        return TaxonomyVersion(
            id=row.id,
            taxonomy_id=row.taxonomy_id,
            version=row.version,
            label=row.label,
            status=VersionStatus(row.status),
            created_at=row.created_at,
            validated_at=row.validated_at,
            terms=[_term(t) for t in terms],
        )
