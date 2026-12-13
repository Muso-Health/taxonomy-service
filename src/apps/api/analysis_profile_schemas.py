from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from pydantic import Field as Pydantic

from apps.api.schemas import ServiceTermOut, SignatureOut
from taxonomy.application.analysis_profile_governance import AnalysisProfileValidationView
from taxonomy.application.analysis_profiles import (
    AnalysisProfileDetail,
    CreatedAnalysisProfile,
    ResolvedAnalysisProfile,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import (
    AnalysisProfileVersionSummary,
    ProfileReferences,
    profile_references,
)
from taxonomy.domain.model.version import VersionStatus

DIGEST_DESCRIPTION = (
    "sha256 hex of the resolved content of the three pieces (the taxonomy's terms, the "
    "prompt's body, the own instructions' body): the version's identity across environments; "
    "null until validated"
)


class ProfileReferencesBody(BaseModel):
    """What a profile version runs with, located in this environment by stable handles."""

    model_config = ConfigDict(extra="forbid")

    taxonomy_slug: str = Pydantic(description="The taxonomy's slug")
    taxonomy_version: int = Pydantic(description="A validated version of that taxonomy")
    prompt_key: str = Pydantic(description="The prompt's key")
    prompt_version: int = Pydantic(
        description="A validated version of that prompt, holding {taxonomy} exactly once"
    )
    own_instructions_key: str = Pydantic(description="The own instructions' key")
    own_instructions_version: int = Pydantic(
        description="A validated version of those own instructions"
    )

    def to_domain(self) -> ProfileReferences:
        """Their shape checked (slugs, versions 1 or more): 422 otherwise."""
        return profile_references(**self.model_dump())

    @classmethod
    def of(cls, references: ProfileReferences) -> Self:
        return cls(
            taxonomy_slug=references.taxonomy_slug,
            taxonomy_version=references.taxonomy_version,
            prompt_key=references.prompt_key,
            prompt_version=references.prompt_version,
            own_instructions_key=references.own_instructions_key,
            own_instructions_version=references.own_instructions_version,
        )


class AnalysisProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Pydantic(description="A slug, unique and immutable")
    name: str
    description: str = ""
    content_owner_team_id: UUID
    references: ProfileReferencesBody | None = Pydantic(
        default=None, description="The draft's three references; null: set later"
    )


class AnalysisProfileReferencesPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    references: ProfileReferencesBody = Pydantic(
        description="The three references; checked against what they point at on submit"
    )


class AnalysisProfileDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    copy_from_version: int | None = Pydantic(
        default=None,
        description="The version whose references are copied; null: the active version",
    )
    label: str | None = None


class AnalysisProfileOut(BaseModel):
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
    def of(cls, aggregate: AnalysisProfile) -> Self:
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


class AnalysisProfileVersionOut(BaseModel):
    id: UUID
    analysis_profile_id: UUID
    version: int
    label: str | None
    status: VersionStatus
    references: ProfileReferencesBody | None = Pydantic(
        description="Null while a draft's references are to be set"
    )
    digest: str | None = Pydantic(description=DIGEST_DESCRIPTION)
    created_at: datetime
    validated_at: datetime | None
    author_oid: str | None
    author_display_name: str | None
    deprecated_at: datetime | None

    @classmethod
    def of(cls, summary: AnalysisProfileVersionSummary) -> Self:
        return cls(
            id=summary.id,
            analysis_profile_id=summary.analysis_profile_id,
            version=summary.version,
            label=summary.label,
            status=summary.status,
            references=(
                ProfileReferencesBody.of(summary.references)
                if summary.references is not None
                else None
            ),
            digest=summary.digest,
            created_at=summary.created_at,
            validated_at=summary.validated_at,
            author_oid=summary.author_oid,
            author_display_name=summary.author_display_name,
            deprecated_at=summary.deprecated_at,
        )


class CreatedAnalysisProfileOut(BaseModel):
    analysis_profile: AnalysisProfileOut
    draft: AnalysisProfileVersionOut

    @classmethod
    def of(cls, created: CreatedAnalysisProfile) -> Self:
        return cls(
            analysis_profile=AnalysisProfileOut.of(created.analysis_profile),
            draft=AnalysisProfileVersionOut.of(created.draft),
        )


class AnalysisProfileDetailOut(AnalysisProfileOut):
    can_edit: bool = Pydantic(
        description="Whether the caller covers the content owner team for every country"
    )
    active_version: int | None = Pydantic(description="The active version's number")
    versions: list[AnalysisProfileVersionOut] = Pydantic(
        description="Every version, by number, with its references and digest"
    )

    @classmethod
    def of_detail(cls, detail: AnalysisProfileDetail) -> Self:
        return cls(
            **AnalysisProfileOut.of(detail.analysis_profile).model_dump(),
            can_edit=detail.can_edit,
            active_version=detail.active_version,
            versions=[AnalysisProfileVersionOut.of(v) for v in detail.versions],
        )


class AnalysisProfileStageOut(BaseModel):
    id: UUID
    role: str
    team_id: UUID = Pydantic(description="Snapshot of the content owner team at submission")
    required_signatures: int
    opened_at: datetime
    signatures: list[SignatureOut]


class AnalysisProfileValidationOut(BaseModel):
    analysis_profile_key: str
    version: int
    status: VersionStatus
    validated_at: datetime | None
    digest: str | None = Pydantic(description=DIGEST_DESCRIPTION)
    stage: AnalysisProfileStageOut

    @classmethod
    def of(cls, view: AnalysisProfileValidationView) -> Self:
        stage = view.stage
        return cls(
            analysis_profile_key=view.key,
            version=view.version.version,
            status=view.version.status,
            validated_at=view.version.validated_at,
            digest=view.version.digest,
            stage=AnalysisProfileStageOut(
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


class ServiceProfileTaxonomyOut(BaseModel):
    slug: str
    version: int
    terms: list[ServiceTermOut] = Pydantic(description="Root terms in order, children nested")


class ServiceProfilePromptOut(BaseModel):
    key: str
    version: int
    body: str = Pydantic(description="The template, exactly as stored")


class ServiceProfileOwnInstructionsOut(BaseModel):
    key: str
    version: int
    body: str = Pydantic(description="The entity dictionary, exactly as stored")


class ServiceAnalysisProfileOut(BaseModel):
    """A validated profile version for backend consumers: its digest and the three pieces it
    runs with, resolved, in one read."""

    key: str
    version: int = Pydantic(description="The number of the version served, to check a pin")
    status: VersionStatus
    digest: str = Pydantic(
        description="sha256 hex of the resolved content of the three pieces: the same content "
        "has the same digest in every environment"
    )
    taxonomy: ServiceProfileTaxonomyOut
    prompt: ServiceProfilePromptOut
    own_instructions: ServiceProfileOwnInstructionsOut

    @classmethod
    def of(cls, resolved: ResolvedAnalysisProfile) -> Self:
        content, version = resolved.content, resolved.version
        references = content.references
        assert version.digest is not None  # served versions are validated
        return cls(
            key=resolved.analysis_profile.key,
            version=version.version,
            status=version.status,
            digest=version.digest,
            taxonomy=ServiceProfileTaxonomyOut(
                slug=references.taxonomy_slug,
                version=content.taxonomy.version.version,
                terms=[ServiceTermOut.of(n) for n in content.taxonomy.terms],
            ),
            prompt=ServiceProfilePromptOut(
                key=references.prompt_key,
                version=content.prompt.version,
                body=content.prompt.body,
            ),
            own_instructions=ServiceProfileOwnInstructionsOut(
                key=references.own_instructions_key,
                version=content.own_instructions.version,
                body=content.own_instructions.body,
            ),
        )
