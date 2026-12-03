"""Machine-to-machine reads of prompts for backend consumers (the analyzer): authenticated by
the X-Api-Key read key only, like the taxonomy service reads."""

from fastapi import APIRouter

from apps.api.dependencies import ContainerDep, ServiceCaller
from apps.api.prompt_schemas import ServicePromptOut
from config.container import build_resolve_prompt
from taxonomy.application.prompts import ResolvePrompt

router = APIRouter(
    prefix="/service/prompts",
    tags=["service"],
    dependencies=[ServiceCaller],
    responses={401: {"description": "Missing or invalid X-Api-Key"}},
)


@router.get(
    "/{key}/active",
    responses={404: {"description": "No such prompt, or no active version"}},
)
async def get_active(container: ContainerDep, key: str) -> ServicePromptOut:
    resolved = await container.query(build_resolve_prompt, ResolvePrompt(key))
    return ServicePromptOut.of(resolved)


@router.get(
    "/{key}/versions/{version}",
    responses={404: {"description": "No such prompt or validated version"}},
)
async def get_version(container: ContainerDep, key: str, version: int) -> ServicePromptOut:
    resolved = await container.query(build_resolve_prompt, ResolvePrompt(key, version))
    return ServicePromptOut.of(resolved)
