from uuid import UUID, uuid4

from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptValidationStage, PromptVersion
from taxonomy.domain.model.validation import CONTENT_OWNER, Signature
from taxonomy.domain.model.version import VersionStatus
from tests.taxonomy.domain.builders import AUTHOR, LATER, NOW, TEAM

BODY = "Classify the feedback.\n{taxonomy}\n"


def a_prompt(*, key: str = "analyzer", required_signatures: int = 1) -> Prompt:
    return Prompt.create(
        id=uuid4(),
        key=key,
        name="Analyzer",
        description="Classifies feedback",
        content_owner_team_id=TEAM,
        required_signatures=required_signatures,
        now=NOW,
    )


def a_prompt_stage(*, signed: bool, required: int = 1) -> PromptValidationStage:
    return PromptValidationStage(
        id=uuid4(),
        role=CONTENT_OWNER,
        team_id=TEAM,
        required_signatures=required,
        opened_at=NOW,
        signatures=tuple(Signature(f"signer-{i}", LATER) for i in range(required))
        if signed
        else (),
    )


def a_prompt_version(
    prompt_id: UUID | None = None,
    *,
    version: int = 1,
    status: VersionStatus = VersionStatus.DRAFT,
    body: str = BODY,
) -> PromptVersion:
    """A version in any status; a non-draft one carries a matching validation stage."""
    validation = (
        None
        if status is VersionStatus.DRAFT
        else a_prompt_stage(signed=status is VersionStatus.VALIDATED)
    )
    return PromptVersion(
        id=uuid4(),
        prompt_id=prompt_id or uuid4(),
        version=version,
        label=None,
        status=status,
        body=body,
        created_at=NOW,
        validated_at=LATER if status is VersionStatus.VALIDATED else None,
        author_oid=AUTHOR,
        validation=validation,
    )
