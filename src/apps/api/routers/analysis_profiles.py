"""Global analysis profiles (what the semantic analyser runs with: a taxonomy version, a
prompt version, an own instructions version): editing and governance, for callers covering
the content owner team. Submitting checks the references and digests their content."""

from typing import Any

from fastapi import APIRouter, status

from apps.api.analysis_profile_schemas import (
    AnalysisProfileDetailOut,
    AnalysisProfileDraftIn,
    AnalysisProfileIn,
    AnalysisProfileOut,
    AnalysisProfileReferencesPatch,
    AnalysisProfileValidationOut,
    AnalysisProfileVersionOut,
    CreatedAnalysisProfileOut,
)
from apps.api.dependencies import ContainerDep, CurrentActor
from apps.api.schemas import ActiveIn
from config.container import (
    build_create_analysis_profile,
    build_deprecate_analysis_profile_version,
    build_get_analysis_profile,
    build_get_analysis_profile_validation,
    build_open_analysis_profile_draft,
    build_set_active_analysis_profile_version,
    build_set_analysis_profile_references,
    build_sign_analysis_profile_version,
    build_submit_analysis_profile_version,
)
from taxonomy.application.analysis_profile_governance import (
    DeprecateAnalysisProfileVersion,
    GetAnalysisProfileValidation,
    SetActiveAnalysisProfileVersion,
    SignAnalysisProfileVersion,
    SubmitAnalysisProfileVersion,
)
from taxonomy.application.analysis_profiles import (
    CreateAnalysisProfile,
    GetAnalysisProfileDetail,
    OpenAnalysisProfileDraft,
    SetAnalysisProfileReferences,
)

router = APIRouter(prefix="/analysis-profiles", tags=["analysis-profiles"])

VersionPath = "/{key}/versions/{version}"


def _refusals(conflict: str) -> dict[int | str, dict[str, Any]]:
    return {
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": conflict},
    }


@router.get("/{key}")
async def get_analysis_profile(
    container: ContainerDep, actor: CurrentActor, key: str
) -> AnalysisProfileDetailOut:
    """The profile with its versions (references and digests), and whether the caller may
    edit it."""
    detail = await container.call(
        build_get_analysis_profile, GetAnalysisProfileDetail(actor.id, key)
    )
    return AnalysisProfileDetailOut.of_detail(detail)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=_refusals("The key is used, or the team is not in the catalog"),
)
async def create_analysis_profile(
    container: ContainerDep, actor: CurrentActor, body: AnalysisProfileIn
) -> CreatedAnalysisProfileOut:
    """The profile and its draft version 1."""
    created = await container.call(
        build_create_analysis_profile,
        CreateAnalysisProfile(
            actor=actor.id,
            key=body.key,
            name=body.name,
            description=body.description,
            content_owner_team_id=body.content_owner_team_id,
            references=body.references.to_domain() if body.references is not None else None,
            actor_display_name=actor.display_name,
        ),
    )
    return CreatedAnalysisProfileOut.of(created)


@router.post(
    "/{key}/drafts",
    status_code=status.HTTP_201_CREATED,
    responses=_refusals("A version is already open: `open_version` names it"),
)
async def open_draft(
    container: ContainerDep, actor: CurrentActor, key: str, body: AnalysisProfileDraftIn
) -> AnalysisProfileVersionOut:
    """The next draft, with the references of the active version or of `copy_from_version`."""
    draft = await container.call(
        build_open_analysis_profile_draft,
        OpenAnalysisProfileDraft(
            actor=actor.id,
            key=key,
            copy_from_version=body.copy_from_version,
            label=body.label,
            actor_display_name=actor.display_name,
        ),
    )
    return AnalysisProfileVersionOut.of(draft)


@router.patch(VersionPath, responses=_refusals("Not a draft"))
async def set_references(
    container: ContainerDep,
    actor: CurrentActor,
    key: str,
    version: int,
    body: AnalysisProfileReferencesPatch,
) -> AnalysisProfileVersionOut:
    """The draft's three references (their shape checked here, their targets on submit)."""
    edited = await container.call(
        build_set_analysis_profile_references,
        SetAnalysisProfileReferences(
            actor=actor.id, key=key, version=version, references=body.references.to_domain()
        ),
    )
    return AnalysisProfileVersionOut.of(edited)


@router.get(
    VersionPath + "/validation",
    responses={404: {"description": "No such analysis profile or version, or never submitted"}},
)
async def get_validation(
    container: ContainerDep, _: CurrentActor, key: str, version: int
) -> AnalysisProfileValidationOut:
    """The version's validation stage and signatures, for any signed-in caller."""
    view = await container.query(
        build_get_analysis_profile_validation, GetAnalysisProfileValidation(key, version)
    )
    return AnalysisProfileValidationOut.of(view)


@router.post(
    VersionPath + "/submit",
    responses=_refusals(
        "Not a draft, or a reference is missing or not validated, or the prompt does not "
        "hold {taxonomy} exactly once"
    ),
)
async def submit_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> AnalysisProfileValidationOut:
    """Opens the validation; the draft's author signs at once when covering the team. The
    references must resolve to validated versions and the prompt hold {taxonomy} exactly
    once; the signature that validates stores the digest of their content."""
    view = await container.call(
        build_submit_analysis_profile_version,
        SubmitAnalysisProfileVersion(actor=actor.id, key=key, version=version),
    )
    return AnalysisProfileValidationOut.of(view)


@router.post(
    VersionPath + "/signatures",
    responses=_refusals("Not in validation, or already signed by the caller"),
)
async def sign_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> AnalysisProfileValidationOut:
    view = await container.call(
        build_sign_analysis_profile_version,
        SignAnalysisProfileVersion(
            actor=actor.id, key=key, version=version, actor_display_name=actor.display_name
        ),
    )
    return AnalysisProfileValidationOut.of(view)


@router.post("/{key}/active", responses=_refusals("Not validated, or deprecated"))
async def set_active_version(
    container: ContainerDep, actor: CurrentActor, key: str, body: ActiveIn
) -> AnalysisProfileOut:
    """Promotes a validated version or rolls back to an earlier one; null clears."""
    aggregate = await container.call(
        build_set_active_analysis_profile_version,
        SetActiveAnalysisProfileVersion(actor=actor.id, key=key, version=body.version),
    )
    return AnalysisProfileOut.of(aggregate)


@router.post(
    VersionPath + "/deprecate", responses=_refusals("Not validated, or the active version")
)
async def deprecate_version(
    container: ContainerDep, actor: CurrentActor, key: str, version: int
) -> AnalysisProfileVersionOut:
    summary = await container.call(
        build_deprecate_analysis_profile_version,
        DeprecateAnalysisProfileVersion(actor=actor.id, key=key, version=version),
    )
    return AnalysisProfileVersionOut.of(summary)
