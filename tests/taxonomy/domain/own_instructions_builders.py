from uuid import UUID, uuid4

from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import (
    OwnInstructionsValidationStage,
    OwnInstructionsVersion,
)
from taxonomy.domain.model.validation import CONTENT_OWNER, Signature
from taxonomy.domain.model.version import VersionStatus
from tests.taxonomy.domain.builders import AUTHOR, LATER, NOW, TEAM

BODY = "malaria: palu; paludisme\nfever: fièvre; corps chaud\n"


def own_instructions(*, key: str = "entities", required_signatures: int = 1) -> OwnInstructions:
    return OwnInstructions.create(
        id=uuid4(),
        key=key,
        name="Entities",
        description="The entity dictionary",
        content_owner_team_id=TEAM,
        required_signatures=required_signatures,
        now=NOW,
    )


def an_own_instructions_stage(*, signed: bool, required: int = 1) -> OwnInstructionsValidationStage:
    return OwnInstructionsValidationStage(
        id=uuid4(),
        role=CONTENT_OWNER,
        team_id=TEAM,
        required_signatures=required,
        opened_at=NOW,
        signatures=tuple(Signature(f"signer-{i}", LATER) for i in range(required))
        if signed
        else (),
    )


def an_own_instructions_version(
    own_instructions_id: UUID | None = None,
    *,
    version: int = 1,
    status: VersionStatus = VersionStatus.DRAFT,
    body: str = BODY,
) -> OwnInstructionsVersion:
    """A version in any status; a non-draft one carries a matching validation stage."""
    validation = (
        None
        if status is VersionStatus.DRAFT
        else an_own_instructions_stage(signed=status is VersionStatus.VALIDATED)
    )
    return OwnInstructionsVersion(
        id=uuid4(),
        own_instructions_id=own_instructions_id or uuid4(),
        version=version,
        label=None,
        status=status,
        body=body,
        created_at=NOW,
        validated_at=LATER if status is VersionStatus.VALIDATED else None,
        author_oid=AUTHOR,
        validation=validation,
    )
