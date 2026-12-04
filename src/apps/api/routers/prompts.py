"""Global prompts: editing and governance, for callers covering the content owner team."""

from typing import Any

from fastapi import APIRouter, status

from apps.api.dependencies import ContainerDep, CurrentActor
from apps.api.prompt_schemas import (
    CreatedPromptOut,
    PromptBodyPatch,
    PromptDetailOut,
    PromptDraftIn,
    PromptIn,
    PromptOut,
    PromptValidationOut,
    PromptVersionOut,
)
from apps.api.schemas import ActiveIn
from config.container import (
    build_create_prompt,
    build_deprecate_prompt_version,
    build_edit_prompt_body,
    build_get_prompt,
    build_get_prompt_validation,
    build_open_prompt_draft,
    build_set_active_prompt_version,
    build_sign_prompt_version,
    build_submit_prompt_version,
)
from taxonomy.application.prompt_governance import (
    DeprecatePromptVersion,
    GetPromptValidation,
    SetActivePromptVersion,
    SignPromptVersion,
    SubmitPromptVersion,
)
from taxonomy.application.prompts import (
    CreatePrompt,
    EditPromptBody,
    GetPromptDetail,
    OpenPromptDraft,
)

router = APIRouter(prefix="/prompts", tags=["prompts"])

VersionPath = "/{key}/versions/{version}"


def _refusals(conflict: str) -> dict[int | str, dict[str, Any]]:
    return {
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": conflict},
    }


@router.get("/{key}")
async def get_prompt(container: ContainerDep, actor: CurrentActor, key: str) -> PromptDetailOut:
    """The prompt with its versions and their bodies, and whether the caller may edit."""
    detail = await container.call(build_get_prompt, GetPromptDetail(actor.id, key))
    return PromptDetailOut.of_detail(detail)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=_refusals("The key is used, or the team is not in the catalog"),
)
async def create_prompt(
    container: ContainerDep, actor: CurrentActor, body: PromptIn
) -> CreatedPromptOut:
    """The prompt and its draft version 1."""
    created = await container.call(
        build_create_prompt,
        CreatePrompt(
            actor=actor.id,
            key=body.key,
            name=body.name,
            description=body.description,
            content_owner_team_id=body.content_owner_team_id,
            body=body.body,
            actor_display_name=actor.display_name,
        ),
    )
    return CreatedPromptOut.of(created)


@router.post(
    "/{key}/drafts",
    status_code=status.HTTP_201_CREATED,
    responses=_refusals("A version is already open: `open_version` names it"),
)
async def open_draft(
    container: ContainerDep, actor: CurrentActor, key: str, body: PromptDraftIn
) -> PromptVersionOut:
    """The next draft, with the body of the active version or of `copy_from_version`."""
    draft = await container.call(
        build_open_prompt_draft,
        OpenPromptDraft(
            actor=actor.id,
            key=key,
            copy_from_version=body.copy_from_version,
            label=body.label,
            actor_display_name=actor.display_name,
        ),
    )
    return PromptVersionOut.of(draft)


@router.patch(VersionPath, responses=_refusals("Not a draft"))
async def edit_body(
    container: ContainerDep, actor: CurrentActor, key: str, version: int, body: PromptBodyPatch
) -> PromptVersionOut:
    edited = await container.call(
        build_edit_prompt_body,
        EditPromptBody(actor=actor.id, key=key, version=version, body=body.body),
    )
    return PromptVersionOut.of(edited)


@router.get(
    VersionPath + "/validation",
    responses={404: {"description": "No such prompt or version, or never submitted"}},
)
async def get_validation(
    container: ContainerDep, _: CurrentActor, key: str, version: int
) -> PromptValidationOut:
    """The version's validation stage and signatures, for any signed-in caller."""
    view = await container.query(build_get_prompt_validation, GetPromptValidation(key, version))
    return PromptValidationOut.of(view)


@router.post(VersionPath + "/submit", responses=_refusals("Not a draft"))
async def submit_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> PromptValidationOut:
    """Opens the validation; the draft's author signs at once when covering the team."""
    view = await container.call(
        build_submit_prompt_version,
        SubmitPromptVersion(actor=actor.id, key=key, version=version),
    )
    return PromptValidationOut.of(view)


@router.post(
    VersionPath + "/signatures",
    responses=_refusals("Not in validation, or already signed by the caller"),
)
async def sign_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> PromptValidationOut:
    view = await container.call(
        build_sign_prompt_version,
        SignPromptVersion(
            actor=actor.id, key=key, version=version, actor_display_name=actor.display_name
        ),
    )
    return PromptValidationOut.of(view)


@router.post("/{key}/active", responses=_refusals("Not validated, or deprecated"))
async def set_active_version(
    container: ContainerDep, actor: CurrentActor, key: str, body: ActiveIn
) -> PromptOut:
    """Promotes a validated version or rolls back to an earlier one; null clears."""
    prompt = await container.call(
        build_set_active_prompt_version,
        SetActivePromptVersion(actor=actor.id, key=key, version=body.version),
    )
    return PromptOut.of(prompt)


@router.post(
    VersionPath + "/deprecate", responses=_refusals("Not validated, or the active version")
)
async def deprecate_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> PromptVersionOut:
    summary = await container.call(
        build_deprecate_prompt_version,
        DeprecatePromptVersion(actor=actor.id, key=key, version=version),
    )
    return PromptVersionOut.of(summary)
