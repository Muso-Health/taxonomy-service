from fastapi import APIRouter
from pydantic import BaseModel

from apps.api.dependencies import CurrentActor
from apps.api.version import API_VERSION

router = APIRouter()


class Health(BaseModel):
    status: str
    version: str


class Me(BaseModel):
    id: str
    display_name: str | None


@router.get("/health", tags=["health"])
async def health() -> Health:
    return Health(status="ok", version=API_VERSION)


@router.get("/me", tags=["identity"])
async def me(actor: CurrentActor) -> Me:
    """The caller as this service identifies them (the Entra oid)."""
    return Me(id=actor.id, display_name=actor.display_name)
