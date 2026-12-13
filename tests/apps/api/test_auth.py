from fastapi.testclient import TestClient

from apps.api.app import create_app
from config.container import Container
from taxonomy.infrastructure.acl.dev_personas import DevTokenVerifier, persona
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.apps.api.conftest import AUTH, TEAM
from tests.support import OID, sign, valid_claims


def test_a_valid_entra_token_authenticates_as_its_oid(anonymous: TestClient) -> None:
    response = anonymous.get("/me", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"id": OID, "display_name": "Test User"}


def test_the_display_name_is_the_name_then_preferred_username_else_null(
    anonymous: TestClient,
) -> None:
    for claims, expected in (
        ({"name": "Ada", "preferred_username": "ada@example.org"}, "Ada"),
        ({"name": None, "preferred_username": "ada@example.org"}, "ada@example.org"),
        ({"name": None, "email": "ada@example.org"}, None),
        ({"name": None}, None),
    ):
        headers = {"Authorization": f"Bearer {sign(valid_claims(**claims))}"}
        assert anonymous.get("/me", headers=headers).json()["display_name"] == expected, claims


def test_a_missing_token_is_401(anonymous: TestClient) -> None:
    response = anonymous.get("/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_an_invalid_token_is_401(anonymous: TestClient) -> None:
    for header in (
        "Bearer not-a-jwt",
        f"Bearer {sign(valid_claims(scp='openid'))}",
        f"Bearer {sign(valid_claims(), other_key=True)}",
        f"Basic {sign(valid_claims())}",
        "Bearer dev-persona.editor",
    ):
        response = anonymous.get("/me", headers={"Authorization": header})
        assert response.status_code == 401, header


def test_every_taxonomy_route_requires_a_valid_token(anonymous: TestClient) -> None:
    some = "00000000-0000-4000-8000-000000000000"
    for method, path in (
        ("GET", "/taxonomies"),
        ("POST", "/taxonomies"),
        ("GET", f"/taxonomies/{some}"),
        ("GET", f"/taxonomies/{some}/versions"),
        ("GET", f"/taxonomies/{some}/versions/1"),
        ("GET", f"/taxonomies/{some}/active"),
        ("POST", f"/taxonomies/{some}/drafts"),
        ("POST", f"/taxonomies/{some}/versions/1/terms"),
        ("PATCH", f"/taxonomies/{some}/versions/1/terms/{some}"),
        ("DELETE", f"/taxonomies/{some}/versions/1/terms/{some}"),
    ):
        for headers in ({}, {"Authorization": "Bearer nope"}):
            response = anonymous.request(method, path, headers=headers, json={})
            assert response.status_code == 401, (method, path, headers)


def test_dev_persona_authenticates_in_dev_mode() -> None:
    membership = InMemoryMembership()
    membership.grant_every_team(persona("editor").oid)  # as the dev membership wiring does
    container = Container.in_memory(token_verifier=DevTokenVerifier(), membership=membership)
    with TestClient(create_app(container)) as client:
        editor = {"Authorization": "Bearer dev-persona.editor"}
        response = client.get("/me", headers=editor)
        assert response.status_code == 200
        assert response.json()["id"] == persona("editor").oid
        assert client.get("/me", headers={"Authorization": "Bearer x"}).status_code == 401
        created = client.post(
            "/taxonomies",
            headers=editor,
            json={"slug": "t", "name": "T", "content_owner_team_id": TEAM},
        )
        assert created.status_code == 201
