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
