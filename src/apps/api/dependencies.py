from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from apps.api.auth import Actor, actor_from_claims
from apps.api.errors import NotAuthenticated
from config.container import Container

_bearer = HTTPBearer(auto_error=False, bearerFormat="JWT", description="Entra ID access token")
_service_key = APIKeyHeader(
    name="X-Api-Key", auto_error=False, description="The read key of backend consumers"
)


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


ContainerDep = Annotated[Container, Depends(get_container)]


async def current_actor(
    container: ContainerDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Actor:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise NotAuthenticated("Missing bearer token")
    claims = await container.token_verifier.verify(credentials.credentials)
    actor = actor_from_claims(claims) if claims is not None else None
    if actor is None:
        raise NotAuthenticated("Invalid bearer token")
    return actor


CurrentActor = Annotated[Actor, Depends(current_actor)]


async def service_caller(
    container: ContainerDep, key: Annotated[str | None, Depends(_service_key)]
) -> None:
    """A backend consumer of the /service reads: the X-Api-Key matches the read key. Entra
    tokens play no part here, and the key opens no user route."""
    if not container.service_key.matches(key):
        raise NotAuthenticated("Missing or invalid X-Api-Key", scheme="ApiKey")


ServiceCaller = Depends(service_caller)
