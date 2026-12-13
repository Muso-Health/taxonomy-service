"""Global own instructions (entity dictionaries): editing and governance, for callers covering
the content owner team."""

from typing import Any

from fastapi import APIRouter, status

from apps.api.dependencies import ContainerDep, CurrentActor
from apps.api.own_instructions_schemas import (
    CreatedOwnInstructionsOut,
    OwnInstructionsBodyPatch,
    OwnInstructionsDetailOut,
    OwnInstructionsDraftIn,
    OwnInstructionsIn,
    OwnInstructionsOut,
    OwnInstructionsValidationOut,
    OwnInstructionsVersionOut,
)
from apps.api.schemas import ActiveIn
from config.container import (
    build_create_own_instructions,
    build_deprecate_own_instructions_version,
    build_edit_own_instructions_body,
    build_get_own_instructions,
    build_get_own_instructions_validation,
    build_open_own_instructions_draft,
    build_set_active_own_instructions_version,
    build_sign_own_instructions_version,
    build_submit_own_instructions_version,
)
from taxonomy.application.own_instructions import (
    CreateOwnInstructions,
    EditOwnInstructionsBody,
    GetOwnInstructionsDetail,
    OpenOwnInstructionsDraft,
)
from taxonomy.application.own_instructions_governance import (
    DeprecateOwnInstructionsVersion,
    GetOwnInstructionsValidation,
    SetActiveOwnInstructionsVersion,
    SignOwnInstructionsVersion,
    SubmitOwnInstructionsVersion,
)

router = APIRouter(prefix="/own-instructions", tags=["own-instructions"])

VersionPath = "/{key}/versions/{version}"


def _refusals(conflict: str) -> dict[int | str, dict[str, Any]]:
    return {
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": conflict},
    }


@router.get("/{key}")
async def get_own_instructions(
    container: ContainerDep, actor: CurrentActor, key: str
) -> OwnInstructionsDetailOut:
    """The own instructions with their versions and bodies, and whether the caller may edit."""
    detail = await container.call(
        build_get_own_instructions, GetOwnInstructionsDetail(actor.id, key)
    )
    return OwnInstructionsDetailOut.of_detail(detail)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=_refusals("The key is used, or the team is not in the catalog"),
)
async def create_own_instructions(
    container: ContainerDep, actor: CurrentActor, body: OwnInstructionsIn
) -> CreatedOwnInstructionsOut:
    """The own instructions and their draft version 1."""
    created = await container.call(
        build_create_own_instructions,
        CreateOwnInstructions(
            actor=actor.id,
            key=body.key,
            name=body.name,
            description=body.description,
            content_owner_team_id=body.content_owner_team_id,
            body=body.body,
            actor_display_name=actor.display_name,
        ),
    )
    return CreatedOwnInstructionsOut.of(created)


@router.post(
    "/{key}/drafts",
    status_code=status.HTTP_201_CREATED,
    responses=_refusals("A version is already open: `open_version` names it"),
)
async def open_draft(
    container: ContainerDep, actor: CurrentActor, key: str, body: OwnInstructionsDraftIn
) -> OwnInstructionsVersionOut:
    """The next draft, with the body of the active version or of `copy_from_version`."""
    draft = await container.call(
        build_open_own_instructions_draft,
        OpenOwnInstructionsDraft(
            actor=actor.id,
            key=key,
            copy_from_version=body.copy_from_version,
            label=body.label,
            actor_display_name=actor.display_name,
        ),
    )
    return OwnInstructionsVersionOut.of(draft)


@router.patch(VersionPath, responses=_refusals("Not a draft"))
async def edit_body(
    container: ContainerDep,
    actor: CurrentActor,
    key: str,
    version: int,
    body: OwnInstructionsBodyPatch,
) -> OwnInstructionsVersionOut:
    edited = await container.call(
        build_edit_own_instructions_body,
        EditOwnInstructionsBody(actor=actor.id, key=key, version=version, body=body.body),
    )
    return OwnInstructionsVersionOut.of(edited)


@router.get(
    VersionPath + "/validation",
    responses={404: {"description": "No such own instructions or version, or never submitted"}},
)
async def get_validation(
    container: ContainerDep, _: CurrentActor, key: str, version: int
) -> OwnInstructionsValidationOut:
    """The version's validation stage and signatures, for any signed-in caller."""
    view = await container.query(
        build_get_own_instructions_validation, GetOwnInstructionsValidation(key, version)
    )
    return OwnInstructionsValidationOut.of(view)


@router.post(VersionPath + "/submit", responses=_refusals("Not a draft"))
async def submit_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> OwnInstructionsValidationOut:
    """Opens the validation; the draft's author signs at once when covering the team."""
    view = await container.call(
        build_submit_own_instructions_version,
        SubmitOwnInstructionsVersion(actor=actor.id, key=key, version=version),
    )
    return OwnInstructionsValidationOut.of(view)


@router.post(
    VersionPath + "/signatures",
    responses=_refusals("Not in validation, or already signed by the caller"),
)
async def sign_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> OwnInstructionsValidationOut:
    view = await container.call(
        build_sign_own_instructions_version,
        SignOwnInstructionsVersion(
            actor=actor.id, key=key, version=version, actor_display_name=actor.display_name
        ),
    )
    return OwnInstructionsValidationOut.of(view)


@router.post("/{key}/active", responses=_refusals("Not validated, or deprecated"))
async def set_active_version(
    container: ContainerDep, actor: CurrentActor, key: str, body: ActiveIn
) -> OwnInstructionsOut:
    """Promotes a validated version or rolls back to an earlier one; null clears."""
    aggregate = await container.call(
        build_set_active_own_instructions_version,
        SetActiveOwnInstructionsVersion(actor=actor.id, key=key, version=body.version),
    )
    return OwnInstructionsOut.of(aggregate)


@router.post(
    VersionPath + "/deprecate", responses=_refusals("Not validated, or the active version")
)
async def deprecate_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> OwnInstructionsVersionOut:
    summary = await container.call(
        build_deprecate_own_instructions_version,
        DeprecateOwnInstructionsVersion(actor=actor.id, key=key, version=version),
    )
    return OwnInstructionsVersionOut.of(summary)
