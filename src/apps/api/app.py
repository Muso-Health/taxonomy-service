from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from apps.api.errors import install_error_handlers
from apps.api.routers import (
    analysis_profiles,
    health,
    own_instructions,
    prompts,
    service,
    service_analysis_profiles,
    service_own_instructions,
    service_prompts,
    taxonomies,
)
from apps.api.version import API_VERSION
from config.container import Container

# What the browser front sends: the governance and read routes, a Bearer token, JSON bodies.
# No credentials (cookies): the token is a header. X-Api-Key is not allowed: /service is
# for backends.
CORS_METHODS = ("GET", "POST", "PATCH", "DELETE")
CORS_HEADERS = ("Authorization", "Content-Type")


def create_app(container: Container, *, cors_allowed_origins: Sequence[str] = ()) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await container.aclose()

    app = FastAPI(title="Taxonomy service", version=API_VERSION, lifespan=lifespan)
    app.state.container = container
    install_error_handlers(app)
    if cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_allowed_origins),
            allow_methods=list(CORS_METHODS),
            allow_headers=list(CORS_HEADERS),
            allow_credentials=False,
            max_age=600,
        )
    app.include_router(health.router)
    app.include_router(taxonomies.router)
    app.include_router(prompts.router)
    app.include_router(own_instructions.router)
    app.include_router(analysis_profiles.router)
    app.include_router(service.router)
    app.include_router(service_prompts.router)
    app.include_router(service_own_instructions.router)
    app.include_router(service_analysis_profiles.router)
    return app
