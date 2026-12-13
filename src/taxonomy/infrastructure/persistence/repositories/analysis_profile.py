from typing import Any
from uuid import UUID

from sqlalchemy import Row, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from taxonomy.domain.errors import (
    AlreadySigned,
    AnalysisProfileKeyAlreadyUsed,
    DuplicateVersion,
    VersionAlreadyOpen,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import (
    AnalysisProfileValidationStage,
    AnalysisProfileVersion,
    AnalysisProfileVersionSummary,
    ProfileReferences,
)
from taxonomy.domain.model.validation import Signature
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.persistence.errors import violated_constraint
from taxonomy.infrastructure.persistence.schema.analysis_profile_tables import analysis_profile as p
from taxonomy.infrastructure.persistence.schema.analysis_profile_tables import (
    analysis_profile_validation_signature as psig,
)
from taxonomy.infrastructure.persistence.schema.analysis_profile_tables import (
    analysis_profile_validation_stage as pst,
)
from taxonomy.infrastructure.persistence.schema.analysis_profile_tables import (
    analysis_profile_version as pv,
)


class SqlAnalysisProfileRepository:
    def __init__(self, connection: AsyncConnection, *, lock: bool = False) -> None:
        self._conn = connection
        self._lock = lock

    async def add(self, aggregate: AnalysisProfile) -> None:
        try:
            await self._conn.execute(
                insert(p).values(
                    id=aggregate.id,
                    key=aggregate.key,
                    name=aggregate.name,
                    description=aggregate.description,
                    content_owner_team_id=aggregate.content_owner_team_id,
                    active_version_id=aggregate.active_version_id,
                    created_at=aggregate.created_at,
                    updated_at=aggregate.updated_at,
                    required_signatures=aggregate.required_signatures,
                )
            )
        except IntegrityError as error:
            if violated_constraint(error) == "uq_analysis_profile_key":
                raise AnalysisProfileKeyAlreadyUsed(aggregate.key) from None
            raise

    async def get(self, key: str) -> AnalysisProfile | None:
        query = select(p).where(p.c.key == key)
        if self._lock:
            query = query.with_for_update()
        row = (await self._conn.execute(query)).one_or_none()
        if row is None:
            return None
        return AnalysisProfile(
            id=row.id,
            key=row.key,
            name=row.name,
            description=row.description,
            content_owner_team_id=row.content_owner_team_id,
            active_version_id=row.active_version_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            required_signatures=row.required_signatures,
        )

    async def save(self, aggregate: AnalysisProfile) -> None:
        await self._conn.execute(
            update(p)
            .where(p.c.id == aggregate.id)
            .values(active_version_id=aggregate.active_version_id, updated_at=aggregate.updated_at)
        )


def _references(row: Row[Any]) -> ProfileReferences | None:
    if row.taxonomy_slug is None:
        return None
    return ProfileReferences(
        taxonomy_slug=row.taxonomy_slug,
        taxonomy_version=row.taxonomy_version,
        prompt_key=row.prompt_key,
        prompt_version=row.prompt_version,
        own_instructions_key=row.own_instructions_key,
        own_instructions_version=row.own_instructions_version,
    )


def _reference_columns(references: ProfileReferences | None) -> dict[str, object]:
    return {
        "taxonomy_slug": references.taxonomy_slug if references else None,
        "taxonomy_version": references.taxonomy_version if references else None,
        "prompt_key": references.prompt_key if references else None,
        "prompt_version": references.prompt_version if references else None,
        "own_instructions_key": references.own_instructions_key if references else None,
        "own_instructions_version": references.own_instructions_version if references else None,
    }


def _summary(row: Row[Any]) -> AnalysisProfileVersionSummary:
    return AnalysisProfileVersionSummary(
        id=row.id,
        analysis_profile_id=row.analysis_profile_id,
        version=row.version,
        label=row.label,
        status=VersionStatus(row.status),
        references=_references(row),
        digest=row.digest,
        created_at=row.created_at,
        validated_at=row.validated_at,
        author_oid=row.author_oid,
        deprecated_at=row.deprecated_at,
        author_display_name=row.author_display_name,
    )


class SqlAnalysisProfileVersionRepository:
    def __init__(self, connection: AsyncConnection, *, lock: bool = False) -> None:
        self._conn = connection
        self._lock = lock

    async def add(self, version: AnalysisProfileVersion) -> None:
        try:
            await self._conn.execute(
                insert(pv).values(
                    id=version.id,
                    analysis_profile_id=version.analysis_profile_id,
                    version=version.version,
                    label=version.label,
                    status=version.status.value,
                    **_reference_columns(version.references),
                    digest=version.digest,
                    created_at=version.created_at,
                    validated_at=version.validated_at,
                    author_oid=version.author_oid,
                    author_display_name=version.author_display_name,
                    deprecated_at=version.deprecated_at,
                )
            )
        except IntegrityError as error:
            match violated_constraint(error):
                case "uq_analysis_profile_version_one_open":
                    raise VersionAlreadyOpen() from None
                case "uq_analysis_profile_version_analysis_profile_id_version":
                    raise DuplicateVersion(version.version) from None
            raise
        await self._save_validation(version)

    async def get(self, analysis_profile_id: UUID, version: int) -> AnalysisProfileVersion | None:
        return await self._load(
            pv.c.analysis_profile_id == analysis_profile_id, pv.c.version == version
        )

    async def get_by_id(self, version_id: UUID) -> AnalysisProfileVersion | None:
        return await self._load(pv.c.id == version_id)

    async def summaries(self, analysis_profile_id: UUID) -> list[AnalysisProfileVersionSummary]:
        rows = await self._conn.execute(
            select(pv).where(pv.c.analysis_profile_id == analysis_profile_id).order_by(pv.c.version)
        )
        return [_summary(row) for row in rows]

    async def save(self, version: AnalysisProfileVersion) -> None:
        await self._conn.execute(
            update(pv)
            .where(pv.c.id == version.id)
            .values(
                label=version.label,
                status=version.status.value,
                **_reference_columns(version.references),
                digest=version.digest,
                validated_at=version.validated_at,
                deprecated_at=version.deprecated_at,
            )
        )
        await self._save_validation(version)

    async def _save_validation(self, version: AnalysisProfileVersion) -> None:
        """The stage is written once (its snapshots never change), then each new signature."""
        stage = version.validation
        if stage is None:
            return
        stored = await self._conn.scalar(select(pst.c.id).where(pst.c.id == stage.id))
        if stored is None:
            await self._conn.execute(
                insert(pst).values(
                    id=stage.id,
                    analysis_profile_version_id=version.id,
                    role=stage.role,
                    team_id=stage.team_id,
                    required_signatures=stage.required_signatures,
                    opened_at=stage.opened_at,
                )
            )
        signed = set(
            await self._conn.scalars(select(psig.c.signer_oid).where(psig.c.stage_id == stage.id))
        )
        new = [s for s in stage.signatures if s.signer_oid not in signed]
        if not new:
            return
        try:
            await self._conn.execute(
                insert(psig),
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
            if violated_constraint(error) == "pk_analysis_profile_validation_signature":
                raise AlreadySigned(new[0].signer_oid) from None
            raise

    async def _validation_of(self, version_id: UUID) -> AnalysisProfileValidationStage | None:
        stage = (
            await self._conn.execute(
                select(pst).where(pst.c.analysis_profile_version_id == version_id)
            )
        ).one_or_none()
        if stage is None:
            return None
        signatures = await self._conn.execute(
            select(psig)
            .where(psig.c.stage_id == stage.id)
            .order_by(psig.c.signed_at, psig.c.signer_oid)
        )
        return AnalysisProfileValidationStage(
            id=stage.id,
            role=stage.role,
            team_id=stage.team_id,
            required_signatures=stage.required_signatures,
            opened_at=stage.opened_at,
            signatures=tuple(
                Signature(s.signer_oid, s.signed_at, s.signer_display_name) for s in signatures
            ),
        )

    async def _load(self, *conditions: Any) -> AnalysisProfileVersion | None:
        query = select(pv).where(*conditions)
        if self._lock:
            query = query.with_for_update()
        row = (await self._conn.execute(query)).one_or_none()
        if row is None:
            return None
        return AnalysisProfileVersion(
            id=row.id,
            analysis_profile_id=row.analysis_profile_id,
            version=row.version,
            label=row.label,
            status=VersionStatus(row.status),
            references=_references(row),
            digest=row.digest,
            created_at=row.created_at,
            validated_at=row.validated_at,
            author_oid=row.author_oid,
            validation=await self._validation_of(row.id),
            deprecated_at=row.deprecated_at,
            author_display_name=row.author_display_name,
        )
