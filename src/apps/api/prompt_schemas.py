from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from pydantic import Field as Pydantic

from apps.api.schemas import SignatureOut
from taxonomy.application.prompt_governance import PromptValidationView
from taxonomy.application.prompts import CreatedPrompt, PromptDetail, ResolvedPrompt
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptVersionSummary
from taxonomy.domain.model.version import VersionStatus


class PromptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Pydantic(description="A slug, unique and immutable")
    name: str
    description: str = ""
    content_owner_team_id: UUID
    body: str | None = Pydantic(
        default=None,
        description="The draft's template: not blank; {taxonomy} is optional and, if present, "
        "appears exactly once; no other brace; null: written later",
    )


class PromptBodyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Pydantic(
        description="The template: not blank; {taxonomy} is optional and, if present, appears "
        "exactly once; no other brace; kept as sent"
    )


class PromptDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    copy_from_version: int | None = Pydantic(
        default=None, description="The version whose body is copied; null: the active version"
    )
    label: str | None = None


class PromptOut(BaseModel):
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
    def of(cls, prompt: Prompt) -> Self:
        return cls(
            id=prompt.id,
            key=prompt.key,
            name=prompt.name,
            description=prompt.description,
            content_owner_team_id=prompt.content_owner_team_id,
            required_signatures=prompt.required_signatures,
            active_version_id=prompt.active_version_id,
            created_at=prompt.created_at,
            updated_at=prompt.updated_at,
        )


class PromptVersionOut(BaseModel):
    id: UUID
    prompt_id: UUID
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
    def of(cls, summary: PromptVersionSummary) -> Self:
        return cls(
            id=summary.id,
            prompt_id=summary.prompt_id,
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


class CreatedPromptOut(BaseModel):
    prompt: PromptOut
    draft: PromptVersionOut

    @classmethod
    def of(cls, created: CreatedPrompt) -> Self:
        return cls(prompt=PromptOut.of(created.prompt), draft=PromptVersionOut.of(created.draft))


class PromptDetailOut(PromptOut):
    can_edit: bool = Pydantic(
        description="Whether the caller covers the content owner team for every country"
    )
    active_version: int | None = Pydantic(description="The active version's number")
    versions: list[PromptVersionOut] = Pydantic(description="Every version, by number")

    @classmethod
    def of_detail(cls, detail: PromptDetail) -> Self:
        return cls(
            **PromptOut.of(detail.prompt).model_dump(),
            can_edit=detail.can_edit,
            active_version=detail.active_version,
            versions=[PromptVersionOut.of(v) for v in detail.versions],
        )


class PromptStageOut(BaseModel):
    id: UUID
    role: str
    team_id: UUID = Pydantic(description="Snapshot of the content owner team at submission")
    required_signatures: int
    opened_at: datetime
    signatures: list[SignatureOut]


class PromptValidationOut(BaseModel):
    prompt_key: str
    version: int
    status: VersionStatus
    validated_at: datetime | None
    stage: PromptStageOut

    @classmethod
    def of(cls, view: PromptValidationView) -> Self:
        stage = view.stage
        return cls(
            prompt_key=view.key,
            version=view.version.version,
            status=view.version.status,
            validated_at=view.version.validated_at,
            stage=PromptStageOut(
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


class ServicePromptOut(BaseModel):
    """A validated prompt version for backend consumers."""

    key: str
    version: int = Pydantic(description="The number of the version served, to check a pin")
    status: VersionStatus
    body: str = Pydantic(description="The template, exactly as stored")

    @classmethod
    def of(cls, resolved: ResolvedPrompt) -> Self:
        return cls(
            key=resolved.prompt.key,
            version=resolved.version.version,
            status=resolved.version.status,
            body=resolved.version.body,
        )
