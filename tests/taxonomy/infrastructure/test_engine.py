"""The database connection: the Cloud SQL Python Connector when TAXONOMY_CLOUDSQL_INSTANCE is
set, the local TAXONOMY_DATABASE_URL otherwise. Nothing here opens a connection."""

from typing import Any

import pytest
from pydantic import SecretStr

from config.settings import Settings
from taxonomy.infrastructure.persistence.engine import build_database

INSTANCE = "musohealth:us-central1:test"


class FakeConnector:
    """Stands in for google.cloud.sql.connector.Connector."""

    made: list["FakeConnector"] = []  # noqa: RUF012

    def __init__(self, **options: Any) -> None:
        self.options = options
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.closed = False
        FakeConnector.made.append(self)

    async def connect_async(self, instance: str, driver: str, **kwargs: Any) -> object:
        self.calls.append((instance, driver, kwargs))
        return "a raw asyncpg connection"

    async def close_async(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _fresh() -> None:
    FakeConnector.made.clear()


def cloud_sql(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "cloudsql_instance": INSTANCE,
        "db_name": "taxonomy_test",
        "db_user": "taxonomy_test",
        "db_password": SecretStr("pw"),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_without_an_instance_the_local_url_is_used() -> None:
    url = "postgresql+asyncpg://u:p@localhost:55433/taxonomy"
    database = build_database(Settings(_env_file=None, database_url=url))
    assert database.connector is None
    assert database.engine.url.host == "localhost"
    assert database.engine.url.database == "taxonomy"


async def test_with_an_instance_the_cloud_sql_connector_is_used() -> None:
    database = build_database(cloud_sql(), connector_factory=FakeConnector)
    assert database.connector is not None
    assert database.engine.url.drivername == "postgresql+asyncpg"
    assert database.engine.url.host is None  # no TCP address: the connector connects
    assert FakeConnector.made == []  # created lazily, inside the event loop

    assert await database.connector() == "a raw asyncpg connection"
    [connector] = FakeConnector.made
    assert connector.calls == [
        (INSTANCE, "asyncpg", {"user": "taxonomy_test", "password": "pw", "db": "taxonomy_test"})
    ]
    assert connector.options["ip_type"].name == "PUBLIC"
    await database.dispose()
    assert connector.closed


def test_the_instance_wins_over_a_local_url() -> None:
    database = build_database(
        cloud_sql(database_url="postgresql+asyncpg://u:p@localhost/x"),
        connector_factory=FakeConnector,
    )
    assert database.connector is not None


@pytest.mark.parametrize("missing", ["db_name", "db_user", "db_password"])
def test_cloud_sql_needs_name_user_and_password(missing: str) -> None:
    with pytest.raises(ValueError, match=f"TAXONOMY_{missing.upper()}"):
        build_database(cloud_sql(**{missing: None}), connector_factory=FakeConnector)


def test_no_database_configured_refuses_to_start() -> None:
    with pytest.raises(ValueError, match="TAXONOMY_CLOUDSQL_INSTANCE or TAXONOMY_DATABASE_URL"):
        build_database(Settings(_env_file=None))


def test_the_cloud_sql_settings_read_the_taxonomy_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAXONOMY_CLOUDSQL_INSTANCE", INSTANCE)
    monkeypatch.setenv("TAXONOMY_DB_NAME", "n")
    monkeypatch.setenv("TAXONOMY_DB_USER", "u")
    monkeypatch.setenv("TAXONOMY_DB_PASSWORD", "secret-pw")
    monkeypatch.setenv("TAXONOMY_DB_IP_TYPE", "private")
    settings = Settings(_env_file=None)
    assert (settings.cloudsql_instance, settings.db_name, settings.db_user) == (INSTANCE, "n", "u")
    assert settings.db_password is not None
    assert settings.db_password.get_secret_value() == "secret-pw"
    assert "secret-pw" not in repr(settings)
    assert settings.db_ip_type == "private"


@pytest.mark.parametrize("bad", ["test", "musohealth:test", "a:b:c:d:e", "a b:c:d"])
def test_an_instance_is_a_connection_name(bad: str) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, cloudsql_instance=bad)
