"""Machine-to-machine reads of own instructions for backend consumers: authenticated by the
X-Api-Key read key only, like the prompt service reads."""

from fastapi import APIRouter

from apps.api.dependencies import ContainerDep, ServiceCaller
from apps.api.own_instructions_schemas import ServiceOwnInstructionsOut
from config.container import build_resolve_own_instructions
from taxonomy.application.own_instructions import ResolveOwnInstructions

router = APIRouter(
    prefix="/service/own-instructions",
    tags=["service"],
    dependencies=[ServiceCaller],
    responses={401: {"description": "Missing or invalid X-Api-Key"}},
)


@router.get(
    "/{key}/active",
    responses={404: {"description": "No such own instructions, or no active version"}},
)
async def get_active(container: ContainerDep, key: str) -> ServiceOwnInstructionsOut:
    resolved = await container.query(build_resolve_own_instructions, ResolveOwnInstructions(key))
    return ServiceOwnInstructionsOut.of(resolved)


@router.get(
    "/{key}/versions/{version}",
    responses={404: {"description": "No such own instructions or validated version"}},
)
async def get_version(container: ContainerDep, key: str, version: int) -> ServiceOwnInstructionsOut:
    resolved = await container.query(
        build_resolve_own_instructions, ResolveOwnInstructions(key, version)
    )
    return ServiceOwnInstructionsOut.of(resolved)
