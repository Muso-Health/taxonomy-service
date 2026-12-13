"""Machine-to-machine reads for backend consumers (the semantic analyser, the feedback
expert): authenticated by the X-Api-Key read key only, never by an Entra token."""

from uuid import UUID

from fastapi import APIRouter

from apps.api.dependencies import ContainerDep, ServiceCaller
from apps.api.schemas import ServiceVersionOut
from config.container import build_resolve_version, build_resolve_version_by_slug
from taxonomy.application.queries import ResolveVersion, ResolveVersionBySlug

router = APIRouter(
    prefix="/service/taxonomies",
    tags=["service"],
    dependencies=[ServiceCaller],
    responses={401: {"description": "Missing or invalid X-Api-Key"}},
)


@router.get(
    "/{taxonomy_id}/active",
    responses={404: {"description": "No such taxonomy, or no active version"}},
)
async def get_active(container: ContainerDep, taxonomy_id: UUID) -> ServiceVersionOut:
    resolved = await container.query(build_resolve_version, ResolveVersion(taxonomy_id))
    return ServiceVersionOut.of(resolved)


@router.get(
    "/{taxonomy_id}/versions/{version}",
    responses={404: {"description": "No such taxonomy or version"}},
)
async def get_version(
    container: ContainerDep, taxonomy_id: UUID, version: int
) -> ServiceVersionOut:
    resolved = await container.query(build_resolve_version, ResolveVersion(taxonomy_id, version))
    return ServiceVersionOut.of(resolved)


# By slug: the taxonomy's stable handle across environments (the UUID differs per environment).


@router.get(
    "/by-slug/{slug}/active",
    responses={404: {"description": "No taxonomy with this slug, or no active version"}},
)
async def get_active_by_slug(container: ContainerDep, slug: str) -> ServiceVersionOut:
    resolved = await container.query(build_resolve_version_by_slug, ResolveVersionBySlug(slug))
    return ServiceVersionOut.of(resolved)


@router.get(
    "/by-slug/{slug}/versions/{version}",
    responses={404: {"description": "No taxonomy with this slug, or no such validated version"}},
)
async def get_version_by_slug(
    container: ContainerDep, slug: str, version: int
) -> ServiceVersionOut:
    resolved = await container.query(
        build_resolve_version_by_slug, ResolveVersionBySlug(slug, version)
    )
    return ServiceVersionOut.of(resolved)
