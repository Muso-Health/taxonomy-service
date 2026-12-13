"""Machine-to-machine reads of analysis profiles for backend consumers: authenticated by the
X-Api-Key read key only, like the other service reads. A validated version comes with its
digest and its three pieces resolved, so a consumer gets everything it runs with at once."""

from fastapi import APIRouter

from apps.api.analysis_profile_schemas import ServiceAnalysisProfileOut
from apps.api.dependencies import ContainerDep, ServiceCaller
from config.container import build_resolve_analysis_profile
from taxonomy.application.analysis_profiles import ResolveAnalysisProfile

router = APIRouter(
    prefix="/service/analysis-profiles",
    tags=["service"],
    dependencies=[ServiceCaller],
    responses={401: {"description": "Missing or invalid X-Api-Key"}},
)


@router.get(
    "/{key}/active",
    responses={404: {"description": "No such analysis profile, or no active version"}},
)
async def get_active(container: ContainerDep, key: str) -> ServiceAnalysisProfileOut:
    resolved = await container.query(build_resolve_analysis_profile, ResolveAnalysisProfile(key))
    return ServiceAnalysisProfileOut.of(resolved)


@router.get(
    "/{key}/versions/{version}",
    responses={404: {"description": "No such analysis profile or validated version"}},
)
async def get_version(container: ContainerDep, key: str, version: int) -> ServiceAnalysisProfileOut:
    resolved = await container.query(
        build_resolve_analysis_profile, ResolveAnalysisProfile(key, version)
    )
    return ServiceAnalysisProfileOut.of(resolved)
