from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import Row, delete, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from taxonomy.domain.errors import (
    AlreadySigned,
    DuplicateTermCode,
    DuplicateVersion,
    VersionAlreadyOpen,
)
from taxonomy.domain.model.validation import Signature, ValidationStage
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus, VersionSummary
from taxonomy.infrastructure.persistence.errors import violated_constraint
from taxonomy.infrastructure.persistence.schema.tables import SIBLING_CODE
from taxonomy.infrastructure.persistence.schema.tables import taxonomy_version as tv
from taxonomy.infrastructure.persistence.schema.tables import term as tm
from taxonomy.infrastructure.persistence.schema.tables import validation_signature as vsig
from taxonomy.infrastructure.persistence.schema.tables import validation_stage as vst

_CODE_UNIQUE = SIBLING_CODE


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
        author_oid=row.author_oid,
        deprecated_at=row.deprecated_at,
        author_display_name=row.author_display_name,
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
                    author_oid=version.author_oid,
                    author_display_name=version.author_display_name,
                    deprecated_at=version.deprecated_at,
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
        await self._save_validation(version)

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
        first), updates, then deletes (cascading to the stored subtree). Sibling-code
        uniqueness is deferred inside the save, so codes may move between terms or parents,
        and checked before it returns."""
        await self._conn.execute(
            update(tv)
            .where(tv.c.id == version.id)
            .values(
                label=version.label,
                status=version.status.value,
                validated_at=version.validated_at,
                deprecated_at=version.deprecated_at,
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
        await self._save_validation(version)

    async def _save_validation(self, version: TaxonomyVersion) -> None:
        """The stage is written once (its snapshots never change), then each new signature."""
        stage = version.validation
        if stage is None:
            return
        stored = await self._conn.scalar(select(vst.c.id).where(vst.c.id == stage.id))
        if stored is None:
            await self._conn.execute(
                insert(vst).values(
                    id=stage.id,
                    taxonomy_version_id=version.id,
                    role=stage.role,
                    team_id=stage.team_id,
                    countries=sorted(stage.countries),
                    required_signatures=stage.required_signatures,
                    opened_at=stage.opened_at,
                )
            )
        signed = set(
            await self._conn.scalars(select(vsig.c.signer_oid).where(vsig.c.stage_id == stage.id))
        )
        new = [s for s in stage.signatures if s.signer_oid not in signed]
        if not new:
            return
        try:
            await self._conn.execute(
                insert(vsig),
                [
                    {
                        "stage_id": stage.id,
                        "signer_oid": s.signer_oid,
                        "signed_at": s.signed_at,
                        "signer_display_name": s.signer_display_name,
                    }
                    for s in new
                ],
            )
        except IntegrityError as error:
            if violated_constraint(error) == "pk_validation_signature":
                raise AlreadySigned(new[0].signer_oid) from None
            raise

    async def _validation_of(self, version_id: UUID) -> ValidationStage | None:
        stage = (
            await self._conn.execute(select(vst).where(vst.c.taxonomy_version_id == version_id))
        ).one_or_none()
        if stage is None:
            return None
        signatures = await self._conn.execute(
            select(vsig)
            .where(vsig.c.stage_id == stage.id)
            .order_by(vsig.c.signed_at, vsig.c.signer_oid)
        )
        return ValidationStage(
            id=stage.id,
            role=stage.role,
            team_id=stage.team_id,
            countries=frozenset(stage.countries),
            required_signatures=stage.required_signatures,
            opened_at=stage.opened_at,
            signatures=tuple(
                Signature(s.signer_oid, s.signed_at, s.signer_display_name) for s in signatures
            ),
        )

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
            author_oid=row.author_oid,
            validation=await self._validation_of(row.id),
            terms=[_term(t) for t in terms],
            deprecated_at=row.deprecated_at,
            author_display_name=row.author_display_name,
        )
