from uuid import uuid4

import pytest
from pydantic import SecretStr

from config.container import membership_for
from config.settings import Settings
from taxonomy.infrastructure.acl.catalog_membership import CatalogMembership
from taxonomy.infrastructure.acl.dev_personas import persona
from taxonomy.infrastructure.memory.membership import InMemoryMembership


@pytest.fixture(autouse=True)
def _not_on_cloud_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("CLOUD_RUN_JOB", raising=False)


def catalog_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "entra_tenant_id": "t",
        "entra_client_id": "c",
        "membership_provider": "catalog",
        "catalog_url": "https://catalog.example",
        "catalog_service_key": SecretStr("k"),
        "catalog_timeout_seconds": 3,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


async def test_the_dev_provider_is_the_in_memory_personas() -> None:
    membership = membership_for(Settings(_env_file=None, membership_provider="dev"))
    assert isinstance(membership, InMemoryMembership)
    for name in ("admin", "editor"):
        assert await membership.covers(persona(name).oid, uuid4(), frozenset({"ML"}))
    assert not await membership.covers(persona("reader").oid, uuid4(), frozenset({"ML"}))


def test_the_catalog_provider_is_the_http_adapter() -> None:
    membership = membership_for(catalog_settings())
    assert isinstance(membership, CatalogMembership)
    assert membership.timeout_seconds == 3


def test_the_provider_follows_the_auth_mode_unless_set() -> None:
    assert Settings(_env_file=None, auth_mode="dev").effective_membership_provider == "dev"
    assert Settings(_env_file=None).effective_membership_provider == "catalog"
    explicit = Settings(_env_file=None, auth_mode="dev", membership_provider="catalog")
    assert explicit.effective_membership_provider == "catalog"


@pytest.mark.parametrize(
    "overrides",
    [{"catalog_url": ""}, {"catalog_service_key": None}, {"catalog_service_key": SecretStr(" ")}],
)
def test_the_catalog_provider_refuses_to_start_unconfigured(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="TAXONOMY_CATALOG_"):
        membership_for(catalog_settings(**overrides))


@pytest.mark.parametrize("marker", ["K_SERVICE", "CLOUD_RUN_JOB"])
def test_the_dev_provider_refuses_to_start_on_cloud_run(
    monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    monkeypatch.setenv(marker, "x")
    with pytest.raises(RuntimeError, match="Cloud Run"):
        membership_for(Settings(_env_file=None, membership_provider="dev"))
