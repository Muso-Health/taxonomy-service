from typing import Any
from uuid import UUID

from sqlalchemy import Row, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from taxonomy.domain.errors import (
    AlreadySigned,
    DuplicateVersion,
    OwnInstructionsKeyAlreadyUsed,
    VersionAlreadyOpen,
)
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import (
    OwnInstructionsValidationStage,
    OwnInstructionsVersion,
    OwnInstructionsVersionSummary,
)
from taxonomy.domain.model.validation import Signature
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.persistence.errors import violated_constraint
from taxonomy.infrastructure.persistence.schema.own_instructions_tables import own_instructions as p
from taxonomy.infrastructure.persistence.schema.own_instructions_tables import (
    own_instructions_validation_signature as psig,
)
from taxonomy.infrastructure.persistence.schema.own_instructions_tables import (
    own_instructions_validation_stage as pst,
)
from taxonomy.infrastructure.persistence.schema.own_instructions_tables import (
    own_instructions_version as pv,
)


class SqlOwnInstructionsRepository:
    def __init__(self, connection: AsyncConnection, *, lock: bool = False) -> None:
        self._conn = connection
        self._lock = lock

    async def add(self, aggregate: OwnInstructions) -> None:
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
            if violated_constraint(error) == "uq_own_instructions_key":
                raise OwnInstructionsKeyAlreadyUsed(aggregate.key) from None
            raise

    async def get(self, key: str) -> OwnInstructions | None:
        query = select(p).where(p.c.key == key)
        if self._lock:
            query = query.with_for_update()
        row = (await self._conn.execute(query)).one_or_none()
        if row is None:
            return None
        return OwnInstructions(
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

    async def save(self, aggregate: OwnInstructions) -> None:
        await self._conn.execute(
            update(p)
            .where(p.c.id == aggregate.id)
            .values(active_version_id=aggregate.active_version_id, updated_at=aggregate.updated_at)
        )


def _summary(row: Row[Any]) -> OwnInstructionsVersionSummary:
    return OwnInstructionsVersionSummary(
        id=row.id,
        own_instructions_id=row.own_instructions_id,
        version=row.version,
        label=row.label,
        status=VersionStatus(row.status),
        body=row.body,
        created_at=row.created_at,
        validated_at=row.validated_at,
        author_oid=row.author_oid,
        deprecated_at=row.deprecated_at,
        author_display_name=row.author_display_name,
    )


class SqlOwnInstructionsVersionRepository:
    def __init__(self, connection: AsyncConnection, *, lock: bool = False) -> None:
        self._conn = connection
        self._lock = lock

    async def add(self, version: OwnInstructionsVersion) -> None:
        try:
            await self._conn.execute(
                insert(pv).values(
                    id=version.id,
                    own_instructions_id=version.own_instructions_id,
                    version=version.version,
                    label=version.label,
                    status=version.status.value,
                    body=version.body,
                    created_at=version.created_at,
                    validated_at=version.validated_at,
                    author_oid=version.author_oid,
                    author_display_name=version.author_display_name,
                    deprecated_at=version.deprecated_at,
                )
            )
        except IntegrityError as error:
            match violated_constraint(error):
                case "uq_own_instructions_version_one_open":
                    raise VersionAlreadyOpen() from None
                case "uq_own_instructions_version_own_instructions_id_version":
                    raise DuplicateVersion(version.version) from None
            raise
        await self._save_validation(version)

    async def get(self, own_instructions_id: UUID, version: int) -> OwnInstructionsVersion | None:
        return await self._load(
            pv.c.own_instructions_id == own_instructions_id, pv.c.version == version
        )

    async def get_by_id(self, version_id: UUID) -> OwnInstructionsVersion | None:
        return await self._load(pv.c.id == version_id)

    async def summaries(self, own_instructions_id: UUID) -> list[OwnInstructionsVersionSummary]:
        rows = await self._conn.execute(
            select(pv).where(pv.c.own_instructions_id == own_instructions_id).order_by(pv.c.version)
        )
        return [_summary(row) for row in rows]

    async def save(self, version: OwnInstructionsVersion) -> None:
        await self._conn.execute(
            update(pv)
            .where(pv.c.id == version.id)
            .values(
                label=version.label,
                status=version.status.value,
                body=version.body,
                validated_at=version.validated_at,
                deprecated_at=version.deprecated_at,
            )
        )
        await self._save_validation(version)

    async def _save_validation(self, version: OwnInstructionsVersion) -> None:
        """The stage is written once (its snapshots never change), then each new signature."""
        stage = version.validation
        if stage is None:
            return
        stored = await self._conn.scalar(select(pst.c.id).where(pst.c.id == stage.id))
        if stored is None:
            await self._conn.execute(
                insert(pst).values(
                    id=stage.id,
                    own_instructions_version_id=version.id,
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
            if violated_constraint(error) == "pk_own_instructions_validation_signature":
                raise AlreadySigned(new[0].signer_oid) from None
            raise

    async def _validation_of(self, version_id: UUID) -> OwnInstructionsValidationStage | None:
        stage = (
            await self._conn.execute(
                select(pst).where(pst.c.own_instructions_version_id == version_id)
            )
        ).one_or_none()
        if stage is None:
            return None
        signatures = await self._conn.execute(
            select(psig)
            .where(psig.c.stage_id == stage.id)
            .order_by(psig.c.signed_at, psig.c.signer_oid)
        )
        return OwnInstructionsValidationStage(
            id=stage.id,
            role=stage.role,
            team_id=stage.team_id,
            required_signatures=stage.required_signatures,
            opened_at=stage.opened_at,
            signatures=tuple(
                Signature(s.signer_oid, s.signed_at, s.signer_display_name) for s in signatures
            ),
        )

    async def _load(self, *conditions: Any) -> OwnInstructionsVersion | None:
        query = select(pv).where(*conditions)
        if self._lock:
            query = query.with_for_update()
        row = (await self._conn.execute(query)).one_or_none()
        if row is None:
            return None
        return OwnInstructionsVersion(
            id=row.id,
            own_instructions_id=row.own_instructions_id,
            version=row.version,
            label=row.label,
            status=VersionStatus(row.status),
            body=row.body,
            created_at=row.created_at,
            validated_at=row.validated_at,
            author_oid=row.author_oid,
            validation=await self._validation_of(row.id),
            deprecated_at=row.deprecated_at,
            author_display_name=row.author_display_name,
        )
