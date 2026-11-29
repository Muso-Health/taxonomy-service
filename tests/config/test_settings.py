import pytest

from config.settings import Settings


def test_settings_read_the_taxonomy_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAXONOMY_AUTH_MODE", "dev")
    monkeypatch.setenv("TAXONOMY_ENTRA_TENANT_ID", "tenant")
    monkeypatch.setenv("TAXONOMY_ENTRA_CLIENT_ID", "client")
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", "postgresql+asyncpg://u:p@h/db")
    settings = Settings(_env_file=None)
    assert settings.auth_mode == "dev"
    assert settings.entra_tenant_id == "tenant"
    assert settings.entra_client_id == "client"
    assert settings.database_url == "postgresql+asyncpg://u:p@h/db"


def test_entra_defaults() -> None:
    settings = Settings(_env_file=None, entra_tenant_id="t1")
    assert settings.auth_mode == "entra"
    assert settings.entra_required_scope == "access_as_user"
    assert settings.expected_issuer == "https://login.microsoftonline.com/t1/v2.0"
    assert settings.entra_jwks_url == "https://login.microsoftonline.com/t1/discovery/v2.0/keys"


def test_an_explicit_issuer_wins() -> None:
    settings = Settings(_env_file=None, entra_tenant_id="t1", entra_issuer="https://issuer/")
    assert settings.expected_issuer == "https://issuer/"


def test_an_unknown_auth_mode_refuses_to_start() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, auth_mode="none")


def test_catalog_settings_read_the_taxonomy_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAXONOMY_MEMBERSHIP_PROVIDER", "catalog")
    monkeypatch.setenv("TAXONOMY_CATALOG_URL", "https://catalog.example/")
    monkeypatch.setenv("TAXONOMY_CATALOG_SERVICE_KEY", "secret-key")
    monkeypatch.setenv("TAXONOMY_CATALOG_TIMEOUT_SECONDS", "4.5")
    settings = Settings(_env_file=None)
    assert settings.membership_provider == "catalog"
    assert settings.catalog_url == "https://catalog.example"
    assert settings.catalog_service_key is not None
    assert settings.catalog_service_key.get_secret_value() == "secret-key"
    assert "secret-key" not in repr(settings)
    assert settings.catalog_timeout_seconds == 4.5


@pytest.mark.parametrize(
    "overrides",
    [
        {"membership_provider": "ldap"},
        {"catalog_timeout_seconds": 0},
        {"catalog_url": "ftp://catalog.example"},
        {"catalog_url": "catalog.example"},
    ],
)
def test_bad_catalog_settings_refuse_to_start(overrides: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_the_service_read_key_is_a_secret_without_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAXONOMY_SERVICE_READ_KEY", raising=False)
    assert Settings(_env_file=None).service_read_key is None
    monkeypatch.setenv("TAXONOMY_SERVICE_READ_KEY", "s3cr3t-read")
    settings = Settings(_env_file=None)
    assert settings.service_read_key is not None
    assert settings.service_read_key.get_secret_value() == "s3cr3t-read"
    assert "s3cr3t-read" not in repr(settings)


def test_cors_origins_are_a_comma_separated_allow_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "TAXONOMY_CORS_ALLOWED_ORIGINS",
        " https://data-catalog.test.musohealth.app/ , http://localhost:5173,",
    )
    settings = Settings(_env_file=None)
    assert settings.cors_allowed_origins == (
        "https://data-catalog.test.musohealth.app",
        "http://localhost:5173",
    )


def test_no_cors_origin_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None).cors_allowed_origins == ()
    monkeypatch.setenv("TAXONOMY_CORS_ALLOWED_ORIGINS", "")
    assert Settings(_env_file=None).cors_allowed_origins == ()


@pytest.mark.parametrize(
    "origins",
    [
        "*",
        "data-catalog.example",
        "https://catalog.example/app",
        "ftp://catalog.example",
        "https://catalog.example?x=1",
    ],
)
def test_a_cors_origin_must_be_an_exact_http_origin(
    monkeypatch: pytest.MonkeyPatch, origins: str
) -> None:
    monkeypatch.setenv("TAXONOMY_CORS_ALLOWED_ORIGINS", origins)
    with pytest.raises(ValueError):
        Settings(_env_file=None)
