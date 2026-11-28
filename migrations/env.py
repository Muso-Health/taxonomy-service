import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from config.settings import Settings
from taxonomy.infrastructure.persistence.engine import Database, build_database
from taxonomy.infrastructure.persistence.schema import metadata

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = metadata


def _database() -> Database:
    """As the service connects: the Cloud SQL instance (TAXONOMY_CLOUDSQL_INSTANCE) or
    TAXONOMY_DATABASE_URL; without either, sqlalchemy.url of alembic.ini (local fallback)."""
    settings = Settings()
    if settings.cloudsql_instance or settings.database_url:
        return build_database(settings, poolclass=pool.NullPool)
    url = config.get_main_option("sqlalchemy.url")
    if not url:
        raise RuntimeError(
            "Set TAXONOMY_CLOUDSQL_INSTANCE, TAXONOMY_DATABASE_URL or sqlalchemy.url"
        )
    engine: AsyncEngine = create_async_engine(url, poolclass=pool.NullPool)
    return Database(engine=engine)


def _offline_url() -> str:
    settings = Settings()
    return settings.database_url or config.get_main_option("sqlalchemy.url") or ""


def run_migrations_offline() -> None:
    context.configure(
        url=_offline_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    database = _database()
    try:
        async with database.engine.connect() as connection:
            await connection.run_sync(_run_sync)
    finally:
        await database.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
