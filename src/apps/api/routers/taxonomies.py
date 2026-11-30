from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from apps.api.dependencies import ContainerDep, CurrentActor
from apps.api.schemas import (
    ActiveIn,
    CreatedTaxonomyOut,
    OpenDraftIn,
    TaxonomyDetailOut,
    TaxonomyIn,
    TaxonomyList,
    TaxonomyListItemOut,
    TaxonomyOut,
    TaxonomyPatch,
    TermIn,
    TermOut,
    TermPatch,
    ValidationOut,
    VersionContentOut,
    VersionList,
    VersionOut,
)
from config.container import (
    build_add_term,
    build_create_taxonomy,
    build_deprecate_version,
    build_edit_term,
    build_get_active_content,
    build_get_taxonomy,
    build_get_validation,
    build_get_version_content,
    build_list_taxonomies,
    build_list_versions,
    build_open_draft,
    build_remove_term,
    build_set_active_version,
    build_sign_version,
    build_submit_version,
    build_update_taxonomy,
)
from taxonomy.application.active import DeprecateVersion, SetActiveVersion
from taxonomy.application.authorization import GetTaxonomyDetail
from taxonomy.application.queries import GetVersion, ListTaxonomies
from taxonomy.application.taxonomies import CreateTaxonomy, OpenDraft, UpdateTaxonomy
from taxonomy.application.terms import AddTerm, EditTerm, RemoveTerm
from taxonomy.application.validation import GetValidation, SignVersion, SubmitVersion
from taxonomy.domain.model.version import UNSET

router = APIRouter(prefix="/taxonomies", tags=["taxonomies"])

TermPath = "/{taxonomy_id}/versions/{version}/terms"


# Reads: any valid token.


@router.get("")
async def list_taxonomies(
    container: ContainerDep,
    _: CurrentActor,
    country: Annotated[
        str | None, Query(description="ISO alpha-2; also lists every-country taxonomies")
    ] = None,
    slug: str | None = None,
) -> TaxonomyList:
    found = await container.query(build_list_taxonomies, ListTaxonomies(country, slug))
    return TaxonomyList(items=[TaxonomyListItemOut.of_listing(t) for t in found])


@router.get("/{taxonomy_id}")
async def get_taxonomy(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID
) -> TaxonomyDetailOut:
    """The metadata, and whether the caller may edit (asks membership, like editing)."""
    detail = await container.call(build_get_taxonomy, GetTaxonomyDetail(actor.id, taxonomy_id))
    return TaxonomyDetailOut.of_detail(detail)


@router.get("/{taxonomy_id}/versions")
async def list_versions(container: ContainerDep, _: CurrentActor, taxonomy_id: UUID) -> VersionList:
    found = await container.query(build_list_versions, taxonomy_id)
    return VersionList(items=[VersionOut.of(v) for v in found])


@router.get("/{taxonomy_id}/versions/{version}")
async def get_version(
    container: ContainerDep, _: CurrentActor, taxonomy_id: UUID, version: int
) -> VersionContentOut:
    content = await container.query(build_get_version_content, GetVersion(taxonomy_id, version))
    return VersionContentOut.of_content(content)


@router.get("/{taxonomy_id}/active", responses={404: {"description": "No active version"}})
async def get_active(
    container: ContainerDep, _: CurrentActor, taxonomy_id: UUID
) -> VersionContentOut:
    content = await container.query(build_get_active_content, taxonomy_id)
    return VersionContentOut.of_content(content)


# Draft editing: a caller covering the content owner team (403 otherwise), checked first.


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        403: {"description": "The caller does not cover the team for the countries assigned"},
        409: {"description": "The slug is used, or the team is not in the catalog"},
    },
)
async def create_taxonomy(
    container: ContainerDep, actor: CurrentActor, body: TaxonomyIn
) -> CreatedTaxonomyOut:
    created = await container.call(
        build_create_taxonomy,
        CreateTaxonomy(
            actor=actor.id,
            slug=body.slug,
            name=body.name,
            description=body.description,
            countries=frozenset(body.countries),
            content_owner_team_id=body.content_owner_team_id,
            required_signatures=body.required_signatures,
            actor_display_name=actor.display_name,
        ),
    )
    return CreatedTaxonomyOut.of(created)


@router.post(
    "/{taxonomy_id}/drafts",
    status_code=status.HTTP_201_CREATED,
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        404: {"description": "No such taxonomy or version to copy, or no active version"},
        409: {"description": "A version is already open: `open_version` names it"},
    },
)
async def open_draft(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, body: OpenDraftIn
) -> VersionContentOut:
    """The next draft, a deep copy (new term ids) of the active version's tree or of
    `copy_from_version`; returned with its nested tree."""
    draft = await container.call(
        build_open_draft,
        OpenDraft(
            actor=actor.id,
            taxonomy_id=taxonomy_id,
            copy_from_version=body.copy_from_version,
            label=body.label,
            actor_display_name=actor.display_name,
        ),
    )
    return VersionContentOut.of_content(draft)


@router.post(
    TermPath,
    status_code=status.HTTP_201_CREATED,
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": "Not a draft, or the code is used"},
    },
)
async def add_term(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, version: int, body: TermIn
) -> TermOut:
    term = await container.call(
        build_add_term,
        AddTerm(
            actor=actor.id,
            taxonomy_id=taxonomy_id,
            version=version,
            code=body.code,
            parent_id=body.parent_id,
            position=body.position,
            fields=[f.to_domain() for f in body.fields],
        ),
    )
    return TermOut.of(term)


@router.patch(
    TermPath + "/{term_id}",
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": "Not a draft, or a sibling under the new parent has the code"},
        422: {"description": "A code change (codes are immutable), or an invalid value"},
    },
)
async def edit_term(
    container: ContainerDep,
    actor: CurrentActor,
    taxonomy_id: UUID,
    version: int,
    term_id: UUID,
    body: TermPatch,
) -> TermOut:
    sent = body.model_fields_set
    term = await container.call(
        build_edit_term,
        EditTerm(
            actor=actor.id,
            taxonomy_id=taxonomy_id,
            version=version,
            term_id=term_id,
            code=body.code if body.code is not None else UNSET,
            parent_id=body.parent_id if "parent_id" in sent else UNSET,
            position=body.position if body.position is not None else UNSET,
            fields=[f.to_domain() for f in body.fields] if body.fields is not None else UNSET,
        ),
    )
    return TermOut.of(term)


@router.delete(
    TermPath + "/{term_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": "Not a draft"},
    },
)
async def remove_term(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, version: int, term_id: UUID
) -> Response:
    await container.call(
        build_remove_term,
        RemoveTerm(actor=actor.id, taxonomy_id=taxonomy_id, version=version, term_id=term_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/{taxonomy_id}",
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": "Team or countries while a version is in validation; slug used"},
    },
)
async def update_taxonomy(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, body: TaxonomyPatch
) -> TaxonomyOut:
    sent = body.model_fields_set
    taxonomy = await container.call(
        build_update_taxonomy,
        UpdateTaxonomy(
            actor=actor.id,
            taxonomy_id=taxonomy_id,
            slug=body.slug if "slug" in sent else UNSET,
            name=body.name if body.name is not None else UNSET,
            description=body.description if body.description is not None else UNSET,
            countries=frozenset(body.countries) if body.countries is not None else UNSET,
            content_owner_team_id=(
                body.content_owner_team_id if body.content_owner_team_id is not None else UNSET
            ),
            required_signatures=(
                body.required_signatures if body.required_signatures is not None else UNSET
            ),
        ),
    )
    return TaxonomyOut.of(taxonomy)


# Validation: the single content_owner stage.


@router.get("/{taxonomy_id}/versions/{version}/validation")
async def get_validation(
    container: ContainerDep, _: CurrentActor, taxonomy_id: UUID, version: int
) -> ValidationOut:
    view = await container.query(build_get_validation, GetValidation(taxonomy_id, version))
    return ValidationOut.of(view)


@router.post(
    "/{taxonomy_id}/versions/{version}/submit",
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": "Not a draft"},
    },
)
async def submit_version(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, version: int
) -> ValidationOut:
    """Opens the validation; the draft's author signs at once when covering the team."""
    view = await container.call(
        build_submit_version,
        SubmitVersion(actor=actor.id, taxonomy_id=taxonomy_id, version=version),
    )
    return ValidationOut.of(view)


@router.post(
    "/{taxonomy_id}/versions/{version}/signatures",
    responses={
        403: {"description": "The caller does not cover the stage's team"},
        409: {"description": "Not in validation, or already signed by the caller"},
    },
)
async def sign_version(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, version: int
) -> ValidationOut:
    view = await container.call(
        build_sign_version,
        SignVersion(
            actor=actor.id,
            taxonomy_id=taxonomy_id,
            version=version,
            actor_display_name=actor.display_name,
        ),
    )
    return ValidationOut.of(view)


# The active version and deprecation.


@router.post(
    "/{taxonomy_id}/active",
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": "Not validated, or deprecated"},
    },
)
async def set_active_version(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, body: ActiveIn
) -> TaxonomyOut:
    """Promotes a validated version or rolls back to an earlier one; null clears."""
    taxonomy = await container.call(
        build_set_active_version,
        SetActiveVersion(actor=actor.id, taxonomy_id=taxonomy_id, version=body.version),
    )
    return TaxonomyOut.of(taxonomy)


@router.post(
    "/{taxonomy_id}/versions/{version}/deprecate",
    responses={
        403: {"description": "The caller does not cover the content owner team"},
        409: {"description": "Not validated, or the active version"},
    },
)
async def deprecate_version(
    container: ContainerDep, actor: CurrentActor, taxonomy_id: UUID, version: int
) -> VersionOut:
    summary = await container.call(
        build_deprecate_version,
        DeprecateVersion(actor=actor.id, taxonomy_id=taxonomy_id, version=version),
    )
    return VersionOut.of(summary)
