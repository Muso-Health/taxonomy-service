"""The database-only container of operational commands (the seed): it needs the database
settings and nothing else, and serves no caller."""

from config.container import Container
from config.settings import Settings


async def test_it_needs_only_the_database_settings() -> None:
    settings = Settings(
        _env_file=None,
        auth_mode="entra",
        entra_tenant_id="",
        entra_client_id="",
        membership_provider="catalog",
        catalog_url="",
        database_url="postgresql+asyncpg://u:p@localhost:1/none",
    )
    container = Container.for_database(settings)
    try:
        assert await container.token_verifier.verify("dev-persona.admin") is None
        assert await container.token_verifier.verify("anything") is None
    finally:
        await container.aclose()
