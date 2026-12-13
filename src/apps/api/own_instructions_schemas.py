from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from pydantic import Field as Pydantic

from apps.api.schemas import SignatureOut
from taxonomy.application.own_instructions import (
    CreatedOwnInstructions,
    OwnInstructionsDetail,
    ResolvedOwnInstructions,
)
from taxonomy.application.own_instructions_governance import OwnInstructionsValidationView
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import OwnInstructionsVersionSummary
from taxonomy.domain.model.version import VersionStatus


class OwnInstructionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Pydantic(description="A slug, unique and immutable")
    name: str
    description: str = ""
    content_owner_team_id: UUID
    body: str | None = Pydantic(
        default=None,
        description="The draft's entity dictionary: one 'label: term; term' per line, blank "
        "lines skipped, every label unique, at least one term per line; null: written later",
    )


class OwnInstructionsBodyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Pydantic(
        description="The entity dictionary: one 'label: term; term' per line, blank lines "
        "skipped, every label unique, at least one term per line; kept as sent"
    )


class OwnInstructionsDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    copy_from_version: int | None = Pydantic(
        default=None, description="The version whose body is copied; null: the active version"
    )
    label: str | None = None


class OwnInstructionsOut(BaseModel):
    id: UUID
    key: str
    name: str
    description: str
    content_owner_team_id: UUID
    required_signatures: int
    active_version_id: UUID | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, aggregate: OwnInstructions) -> Self:
        return cls(
            id=aggregate.id,
            key=aggregate.key,
            name=aggregate.name,
            description=aggregate.description,
            content_owner_team_id=aggregate.content_owner_team_id,
            required_signatures=aggregate.required_signatures,
            active_version_id=aggregate.active_version_id,
            created_at=aggregate.created_at,
            updated_at=aggregate.updated_at,
        )


class OwnInstructionsVersionOut(BaseModel):
    id: UUID
    own_instructions_id: UUID
    version: int
    label: str | None
    status: VersionStatus
    body: str = Pydantic(description="Empty while a draft's body is to be written")
    created_at: datetime
    validated_at: datetime | None
    author_oid: str | None
    author_display_name: str | None
    deprecated_at: datetime | None

    @classmethod
    def of(cls, summary: OwnInstructionsVersionSummary) -> Self:
        return cls(
            id=summary.id,
            own_instructions_id=summary.own_instructions_id,
            version=summary.version,
            label=summary.label,
            status=summary.status,
            body=summary.body,
            created_at=summary.created_at,
            validated_at=summary.validated_at,
            author_oid=summary.author_oid,
            author_display_name=summary.author_display_name,
            deprecated_at=summary.deprecated_at,
        )


class CreatedOwnInstructionsOut(BaseModel):
    own_instructions: OwnInstructionsOut
    draft: OwnInstructionsVersionOut

    @classmethod
    def of(cls, created: CreatedOwnInstructions) -> Self:
        return cls(
            own_instructions=OwnInstructionsOut.of(created.own_instructions),
            draft=OwnInstructionsVersionOut.of(created.draft),
        )


class OwnInstructionsDetailOut(OwnInstructionsOut):
    can_edit: bool = Pydantic(
        description="Whether the caller covers the content owner team for every country"
    )
    active_version: int | None = Pydantic(description="The active version's number")
    versions: list[OwnInstructionsVersionOut] = Pydantic(description="Every version, by number")

    @classmethod
    def of_detail(cls, detail: OwnInstructionsDetail) -> Self:
        return cls(
            **OwnInstructionsOut.of(detail.own_instructions).model_dump(),
            can_edit=detail.can_edit,
            active_version=detail.active_version,
            versions=[OwnInstructionsVersionOut.of(v) for v in detail.versions],
        )


class OwnInstructionsStageOut(BaseModel):
    id: UUID
    role: str
    team_id: UUID = Pydantic(description="Snapshot of the content owner team at submission")
    required_signatures: int
    opened_at: datetime
    signatures: list[SignatureOut]


class OwnInstructionsValidationOut(BaseModel):
    own_instructions_key: str
    version: int
    status: VersionStatus
    validated_at: datetime | None
    stage: OwnInstructionsStageOut

    @classmethod
    def of(cls, view: OwnInstructionsValidationView) -> Self:
        stage = view.stage
        return cls(
            own_instructions_key=view.key,
            version=view.version.version,
            status=view.version.status,
            validated_at=view.version.validated_at,
            stage=OwnInstructionsStageOut(
                id=stage.id,
                role=stage.role,
                team_id=stage.team_id,
                required_signatures=stage.required_signatures,
                opened_at=stage.opened_at,
                signatures=[
                    SignatureOut(
                        signer_oid=s.signer_oid,
                        signer_display_name=s.signer_display_name,
                        signed_at=s.signed_at,
                    )
                    for s in stage.signatures
                ],
            ),
        )


class ServiceOwnInstructionsOut(BaseModel):
    """A validated own instructions version for backend consumers."""

    key: str
    version: int = Pydantic(description="The number of the version served, to check a pin")
    status: VersionStatus
    body: str = Pydantic(description="The entity dictionary, exactly as stored")

    @classmethod
    def of(cls, resolved: ResolvedOwnInstructions) -> Self:
        return cls(
            key=resolved.own_instructions.key,
            version=resolved.version.version,
            status=resolved.version.status,
            body=resolved.version.body,
        )
