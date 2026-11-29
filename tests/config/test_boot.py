"""The application boots and answers /health with each database configuration, without
reaching the database, the catalog or Cloud SQL (all connect lazily)."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from apps.api.app import create_app
from apps.api.version import API_VERSION
from config.container import Container
from config.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
COMMON: dict[str, str] = {
    "TAXONOMY_AUTH_MODE": "entra",
    "TAXONOMY_ENTRA_TENANT_ID": "tenant",
    "TAXONOMY_ENTRA_CLIENT_ID": "client",
    "TAXONOMY_MEMBERSHIP_PROVIDER": "catalog",
    "TAXONOMY_CATALOG_URL": "https://catalog.example",
    "TAXONOMY_CATALOG_SERVICE_KEY": "key",
}
LOCAL = {"TAXONOMY_DATABASE_URL": "postgresql+asyncpg://u:p@127.0.0.1:1/none"}
CLOUD_SQL = {
    "TAXONOMY_CLOUDSQL_INSTANCE": "musohealth:us-central1:test",
    "TAXONOMY_DB_NAME": "taxonomy_test",
    "TAXONOMY_DB_USER": "taxonomy_test",
    "TAXONOMY_DB_PASSWORD": "pw",
}


@pytest.fixture(autouse=True)
def _not_on_cloud_run(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("TAXONOMY_") or name in ("K_SERVICE", "CLOUD_RUN_JOB"):
            monkeypatch.delenv(name)


def settings(database: dict[str, str]) -> Settings:
    values: dict[str, Any] = {
        k.removeprefix("TAXONOMY_").lower(): v for k, v in {**COMMON, **database}.items()
    }
    for secret in ("catalog_service_key", "db_password"):
        if secret in values:
            values[secret] = SecretStr(values[secret])
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize("database", [LOCAL, CLOUD_SQL], ids=["local-url", "cloud-sql"])
def test_health_answers_with_each_database_configuration(database: dict[str, str]) -> None:
    with TestClient(create_app(Container.from_settings(settings(database)))) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": API_VERSION}


@pytest.mark.parametrize("database", [LOCAL, CLOUD_SQL], ids=["local-url", "cloud-sql"])
def test_the_main_module_builds_the_app_from_the_environment(database: dict[str, str]) -> None:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("TAXONOMY_")},
        **COMMON,
        **database,
        "TAXONOMY_CORS_ALLOWED_ORIGINS": "https://front.example",
        "PYTHONPATH": str(ROOT / "src"),
    }
    env.pop("K_SERVICE", None)
    script = (
        "from fastapi.testclient import TestClient\n"
        "import main\n"
        "with TestClient(main.app) as c:\n"
        "    assert c.get('/health').status_code == 200\n"
        "    preflight = c.options('/taxonomies', headers={\n"
        "        'Origin': 'https://front.example',\n"
        "        'Access-Control-Request-Method': 'POST'})\n"
        "    assert preflight.headers['access-control-allow-origin'] == 'https://front.example'\n"
        "print('booted')\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script], cwd="/", env=env, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    assert "booted" in done.stdout


@pytest.mark.parametrize(
    ("configured", "presented", "accepted"),
    [
        ("read-key", "read-key", True),
        (" read-key\n", "read-key", True),  # a secret's trailing newline is not part of it
        ("read-key", "other", False),
        ("   ", "", False),  # blank: no key configured
        (None, "anything", False),
    ],
)
async def test_the_service_read_key_is_wired_from_the_settings(
    configured: str | None, presented: str, accepted: bool
) -> None:
    values = settings(LOCAL)
    values.service_read_key = SecretStr(configured) if configured is not None else None
    container = Container.from_settings(values)
    try:
        assert container.service_key.matches(presented) is accepted
    finally:
        await container.aclose()
