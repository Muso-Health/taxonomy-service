from uuid import UUID, uuid4

from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import (
    AnalysisProfileValidationStage,
    AnalysisProfileVersion,
    ProfileReferences,
)
from taxonomy.domain.model.validation import CONTENT_OWNER, Signature
from taxonomy.domain.model.version import VersionStatus
from tests.taxonomy.domain.builders import AUTHOR, LATER, NOW, TEAM

REFERENCES = ProfileReferences(
    taxonomy_slug="community-feedback",
    taxonomy_version=1,
    prompt_key="classify",
    prompt_version=1,
    own_instructions_key="entities",
    own_instructions_version=1,
)
DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64


def analysis_profile(*, key: str = "default", required_signatures: int = 1) -> AnalysisProfile:
    return AnalysisProfile.create(
        id=uuid4(),
        key=key,
        name="Default",
        description="The analyser's profile",
        content_owner_team_id=TEAM,
        required_signatures=required_signatures,
        now=NOW,
    )


def an_analysis_profile_stage(*, signed: bool, required: int = 1) -> AnalysisProfileValidationStage:
    return AnalysisProfileValidationStage(
        id=uuid4(),
        role=CONTENT_OWNER,
        team_id=TEAM,
        required_signatures=required,
        opened_at=NOW,
        signatures=tuple(Signature(f"signer-{i}", LATER) for i in range(required))
        if signed
        else (),
    )


def an_analysis_profile_version(
    analysis_profile_id: UUID | None = None,
    *,
    version: int = 1,
    status: VersionStatus = VersionStatus.DRAFT,
    references: ProfileReferences | None = REFERENCES,
    digest: str = DIGEST,
) -> AnalysisProfileVersion:
    """A version in any status; a non-draft one carries a matching validation stage, a
    validated one its digest."""
    validated = status is VersionStatus.VALIDATED
    return AnalysisProfileVersion(
        id=uuid4(),
        analysis_profile_id=analysis_profile_id or uuid4(),
        version=version,
        label=None,
        status=status,
        references=references,
        digest=digest if validated else None,
        created_at=NOW,
        validated_at=LATER if validated else None,
        author_oid=AUTHOR,
        validation=None
        if status is VersionStatus.DRAFT
        else an_analysis_profile_stage(signed=validated),
    )
