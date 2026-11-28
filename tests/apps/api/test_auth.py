from fastapi.testclient import TestClient

from apps.api.app import create_app
from config.container import Container
from taxonomy.infrastructure.acl.dev_personas import DevTokenVerifier, persona
from tests.support import OID, sign, valid_claims


def test_a_valid_entra_token_authenticates_as_its_oid(client: TestClient) -> None:
    response = client.get("/me", headers={"Authorization": f"Bearer {sign(valid_claims())}"})
    assert response.status_code == 200
    assert response.json() == {"id": OID, "display_name": "Test User"}


def test_a_missing_token_is_401(client: TestClient) -> None:
    response = client.get("/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_an_invalid_token_is_401(client: TestClient) -> None:
    for header in (
        "Bearer not-a-jwt",
        f"Bearer {sign(valid_claims(scp='openid'))}",
        f"Bearer {sign(valid_claims(), other_key=True)}",
        f"Basic {sign(valid_claims())}",
        "Bearer dev-persona.editor",
    ):
        response = client.get("/me", headers={"Authorization": header})
        assert response.status_code == 401, header


def test_dev_persona_authenticates_in_dev_mode() -> None:
    container = Container.in_memory(token_verifier=DevTokenVerifier())
    with TestClient(create_app(container)) as client:
        response = client.get("/me", headers={"Authorization": "Bearer dev-persona.editor"})
        assert response.status_code == 200
        assert response.json()["id"] == persona("editor").oid
        assert client.get("/me", headers={"Authorization": "Bearer x"}).status_code == 401
