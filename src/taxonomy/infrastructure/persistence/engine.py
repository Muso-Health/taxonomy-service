"""The database engine: the Cloud SQL Python Connector (async, asyncpg) when
TAXONOMY_CLOUDSQL_INSTANCE is set, the TAXONOMY_DATABASE_URL otherwise."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

if TYPE_CHECKING:
    from collections.abc import Callable

    from config.settings import Settings

_IP_TYPES = {"public": "PUBLIC", "private": "PRIVATE", "psc": "PSC"}


def _cloud_sql_connector(**options: Any) -> Any:
    from google.cloud.sql.connector import Connector

    return Connector(**options)


class CloudSqlCreator:
    """The engine's async_creator. The Connector is created lazily, inside the running event
    loop it is bound to (never at import, so building the app connects to nothing)."""

    def __init__(
        self, settings: Settings, connector_factory: Callable[..., Any] = _cloud_sql_connector
    ) -> None:
        for name in ("db_name", "db_user", "db_password"):
            if getattr(settings, name) is None:
                raise ValueError(
                    f"TAXONOMY_{name.upper()} is required with TAXONOMY_CLOUDSQL_INSTANCE"
                )
        assert settings.db_password is not None
        self._instance = str(settings.cloudsql_instance)
        self._kwargs: dict[str, Any] = {
            "user": settings.db_user,
            "password": settings.db_password.get_secret_value(),
            "db": settings.db_name,
        }
        self._ip_type = settings.db_ip_type
        self._factory = connector_factory
        self._connector: Any = None

    async def __call__(self) -> Any:
        if self._connector is None:
            from google.cloud.sql.connector import IPTypes

            self._connector = self._factory(
                ip_type=IPTypes[_IP_TYPES[self._ip_type]],
                refresh_strategy="lazy",
                loop=asyncio.get_running_loop(),
            )
        return await self._connector.connect_async(self._instance, "asyncpg", **self._kwargs)

    async def close(self) -> None:
        if self._connector is not None:
            await self._connector.close_async()
            self._connector = None


@dataclass(frozen=True)
class Database:
    engine: AsyncEngine
    connector: CloudSqlCreator | None = None

    async def dispose(self) -> None:
        await self.engine.dispose()
        if self.connector is not None:
            await self.connector.close()


def build_database(
    settings: Settings,
    *,
    connector_factory: Callable[..., Any] = _cloud_sql_connector,
    **engine_options: Any,
) -> Database:
    """`engine_options` replace the pool settings (e.g. poolclass=NullPool for migrations)."""
    options: dict[str, Any] = engine_options or {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_pre_ping": True,
    }
    if settings.cloudsql_instance:
        creator = CloudSqlCreator(settings, connector_factory)
        engine = create_async_engine("postgresql+asyncpg://", async_creator=creator, **options)
        return Database(engine=engine, connector=creator)
    if not settings.database_url:
        raise ValueError("Set TAXONOMY_CLOUDSQL_INSTANCE or TAXONOMY_DATABASE_URL")
    return Database(engine=create_async_engine(settings.database_url, **options))
