import pytest

from config.container import token_verifier_for
from config.settings import Settings
from taxonomy.infrastructure.acl.dev_personas import DevTokenVerifier
from taxonomy.infrastructure.acl.entra import EntraTokenVerifier


@pytest.fixture(autouse=True)
def _not_on_cloud_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("CLOUD_RUN_JOB", raising=False)


def test_dev_mode_uses_the_persona_verifier() -> None:
    verifier = token_verifier_for(Settings(_env_file=None, auth_mode="dev"))
    assert isinstance(verifier, DevTokenVerifier)


@pytest.mark.parametrize("marker", ["K_SERVICE", "CLOUD_RUN_JOB"])
def test_dev_mode_refuses_to_start_on_cloud_run(
    monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    monkeypatch.setenv(marker, "")
    with pytest.raises(RuntimeError, match="Cloud Run"):
        token_verifier_for(Settings(_env_file=None, auth_mode="dev"))


def test_entra_mode_requires_tenant_and_client() -> None:
    with pytest.raises(ValueError, match="TAXONOMY_ENTRA_TENANT_ID"):
        token_verifier_for(Settings(_env_file=None, auth_mode="entra"))


def test_entra_mode_uses_the_entra_verifier() -> None:
    settings = Settings(_env_file=None, entra_tenant_id="t", entra_client_id="c")
    assert isinstance(token_verifier_for(settings), EntraTokenVerifier)
