from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from apps.api.errors import install_error_handlers
from apps.api.routers import health, service, taxonomies
from apps.api.version import API_VERSION
from config.container import Container


def create_app(container: Container) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await container.aclose()

    app = FastAPI(title="Taxonomy service", version=API_VERSION, lifespan=lifespan)
    app.state.container = container
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(taxonomies.router)
    app.include_router(service.router)
    return app
