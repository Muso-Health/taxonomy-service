from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from config.container import Container
from tests.apps.api.conftest import TEAM, add_term, create, through_validation
from tests.support import OID

# Creating a taxonomy


def test_creating_a_taxonomy_opens_draft_version_1(client: TestClient) -> None:
    created = create(client, countries=["ml", "CI"])
    taxonomy, draft = created["taxonomy"], created["draft"]
    assert taxonomy["slug"] == "icd-10"
    assert taxonomy["name"] == "ICD-10"
    assert taxonomy["description"] == "Diagnoses"
    assert taxonomy["countries"] == ["CI", "ML"]
    assert taxonomy["content_owner_team_id"] == TEAM
    assert taxonomy["active_version_id"] is None
    assert taxonomy["required_signatures"] == 1
    assert taxonomy["created_at"] == taxonomy["updated_at"]
    assert draft["author_oid"] == OID
    assert (draft["taxonomy_id"], draft["version"], draft["status"]) == (
        taxonomy["id"],
        1,
        "draft",
    )
    content = client.get(f"/taxonomies/{taxonomy['id']}/versions/1").json()
    assert content["terms"] == []


def test_slug_and_countries_are_optional(client: TestClient) -> None:
    response = client.post("/taxonomies", json={"name": "T", "content_owner_team_id": TEAM})
    assert response.status_code == 201
    assert response.json()["taxonomy"]["slug"] is None
    assert response.json()["taxonomy"]["countries"] == []


def test_a_used_slug_is_a_conflict(client: TestClient) -> None:
    create(client, slug="icd-10")
    response = client.post(
        "/taxonomies", json={"slug": "icd-10", "name": "T", "content_owner_team_id": TEAM}
    )
    assert response.status_code == 409
    assert len(client.get("/taxonomies").json()["items"]) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"name": " ", "content_owner_team_id": TEAM},
        {"name": "T", "content_owner_team_id": "nope"},
        {"name": "T"},
        {"name": "T", "content_owner_team_id": TEAM, "slug": "Not A Slug"},
        {"name": "T", "content_owner_team_id": TEAM, "countries": ["MLI"]},
    ],
)
def test_invalid_taxonomies_are_422(client: TestClient, body: dict[str, Any]) -> None:
    assert client.post("/taxonomies", json=body).status_code == 422
    assert client.get("/taxonomies").json()["items"] == []


# Opening drafts


def _validate(client: TestClient, container: Container, taxonomy_id: str, number: int) -> None:
    through_validation(client, container, taxonomy_id, number, complete=True)


def _submit(client: TestClient, container: Container, taxonomy_id: str, number: int) -> None:
    through_validation(client, container, taxonomy_id, number, complete=False)


def test_no_draft_opens_while_a_version_is_open(client: TestClient, container: Container) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    response = client.post(f"/taxonomies/{taxonomy_id}/drafts", json={})
    assert response.status_code == 409
    _submit(client, container, taxonomy_id, 1)
    assert client.post(f"/taxonomies/{taxonomy_id}/drafts", json={}).status_code == 409
    versions = client.get(f"/taxonomies/{taxonomy_id}/versions").json()["items"]
    assert [v["version"] for v in versions] == [1]


def test_a_new_draft_takes_the_next_number(client: TestClient, container: Container) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    add_term(client, taxonomy_id, code="A")
    _validate(client, container, taxonomy_id, 1)
    response = client.post(f"/taxonomies/{taxonomy_id}/drafts", json={"label": "2027"})
    assert response.status_code == 201
    draft = response.json()
    assert (draft["version"], draft["status"], draft["label"]) == (2, "draft", "2027")
    assert draft["author_oid"] == OID
    assert client.get(f"/taxonomies/{taxonomy_id}/versions/2").json()["terms"] == []


def test_a_new_draft_can_copy_an_existing_version(client: TestClient, container: Container) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    a = add_term(client, taxonomy_id, code="A", fields=[{"key": "label", "value": "Alpha"}])
    add_term(client, taxonomy_id, code="A1", parent_id=str(a))
    _validate(client, container, taxonomy_id, 1)
    response = client.post(f"/taxonomies/{taxonomy_id}/drafts", json={"copy_from_version": 1})
    assert response.status_code == 201
    copy = client.get(f"/taxonomies/{taxonomy_id}/versions/2").json()["terms"]
    assert [(t["code"], [c["code"] for c in t["children"]]) for t in copy] == [("A", ["A1"])]
    assert copy[0]["id"] != str(a)
    assert copy[0]["children"][0]["parent_id"] == copy[0]["id"]
    assert copy[0]["fields"] == [{"key": "label", "lang": None, "value": "Alpha"}]
    original = client.get(f"/taxonomies/{taxonomy_id}/versions/1").json()["terms"]
    assert original[0]["id"] == str(a)


def test_copying_an_unknown_version_is_404(client: TestClient, container: Container) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    _validate(client, container, taxonomy_id, 1)
    response = client.post(f"/taxonomies/{taxonomy_id}/drafts", json={"copy_from_version": 9})
    assert response.status_code == 404


def test_a_draft_for_an_unknown_taxonomy_is_404(client: TestClient) -> None:
    assert client.post(f"/taxonomies/{uuid4()}/drafts", json={}).status_code == 404


# Editing terms


def _term(client: TestClient, taxonomy_id: str, code: str, version: int = 1) -> dict[str, Any]:
    content = client.get(f"/taxonomies/{taxonomy_id}/versions/{version}").json()
    stack = list(content["terms"])
    while stack:
        node = stack.pop()
        if node["code"] == code:
            found: dict[str, Any] = node
            return found
        stack.extend(node["children"])
    raise AssertionError(f"no term {code}")


def test_add_a_term_with_fields(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    response = client.post(
        f"/taxonomies/{taxonomy_id}/versions/1/terms",
        json={
            "code": "A00",
            "fields": [
                {"key": "label", "lang": "fr", "value": "Choléra"},
                {"key": "example", "value": "Diarrhée aqueuse"},
            ],
        },
    )
    assert response.status_code == 201
    term = response.json()
    assert (term["code"], term["parent_id"], term["position"]) == ("A00", None, 0)
    assert term["fields"][1] == {"key": "example", "lang": None, "value": "Diarrhée aqueuse"}
    assert _term(client, taxonomy_id, "A00")["id"] == term["id"]


def test_a_code_used_by_a_sibling_is_a_conflict(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    a = add_term(client, taxonomy_id, code="A")
    b = add_term(client, taxonomy_id, code="B")
    path = f"/taxonomies/{taxonomy_id}/versions/1/terms"
    assert client.post(path, json={"code": "A"}).status_code == 409
    assert client.patch(f"{path}/{b}", json={"code": "A"}).status_code == 409
    assert _term(client, taxonomy_id, "B")["id"] == str(b)
    client.post(path, json={"code": "X", "parent_id": str(a)})
    assert client.post(path, json={"code": "X", "parent_id": str(a)}).status_code == 409


def test_the_same_code_may_sit_under_different_parents(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    other = add_term(client, taxonomy_id, code="other")
    path = f"/taxonomies/{taxonomy_id}/versions/1/terms"
    response = client.post(path, json={"code": "other", "parent_id": str(other)})
    assert response.status_code == 201
    content = client.get(f"/taxonomies/{taxonomy_id}/versions/1").json()
    assert content["terms"][0]["code"] == "other"
    assert content["terms"][0]["children"][0]["code"] == "other"


@pytest.mark.parametrize(
    "body",
    [
        {"code": ""},
        {"code": "A", "position": -1},
        {"code": "A", "parent_id": "00000000-0000-4000-8000-000000000000"},
        {"code": "A", "fields": [{"key": "", "value": "x"}]},
        {"code": "A", "fields": [{"key": "label", "value": " "}]},
        {"code": "A", "fields": [{"key": "label", "lang": "", "value": "x"}]},
    ],
)
def test_invalid_terms_are_422(client: TestClient, body: dict[str, Any]) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    response = client.post(f"/taxonomies/{taxonomy_id}/versions/1/terms", json=body)
    assert response.status_code == 422, response.text
    assert client.get(f"/taxonomies/{taxonomy_id}/versions/1").json()["terms"] == []


def test_edit_a_terms_code_position_parent_and_fields(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    a = add_term(client, taxonomy_id, code="A", fields=[{"key": "label", "value": "Alpha"}])
    b = add_term(client, taxonomy_id, code="B")
    path = f"/taxonomies/{taxonomy_id}/versions/1/terms/{a}"

    renamed = client.patch(path, json={"code": "A0"})
    assert renamed.status_code == 200
    assert renamed.json()["code"] == "A0"
    assert renamed.json()["fields"] == [{"key": "label", "lang": None, "value": "Alpha"}]

    moved = client.patch(path, json={"parent_id": str(b), "position": 3}).json()
    assert (moved["parent_id"], moved["position"]) == (str(b), 3)

    fields = [
        {"key": "label", "lang": "fr", "value": "Alpha"},
        {"key": "label", "lang": "bm", "value": "A"},
    ]
    refielded = client.patch(path, json={"fields": fields}).json()
    assert refielded["fields"] == fields

    to_root = client.patch(path, json={"parent_id": None}).json()
    assert (to_root["parent_id"], to_root["code"]) == (None, "A0")
    assert _term(client, taxonomy_id, "A0")["fields"] == fields


def test_an_edit_cannot_create_a_cycle_or_clear_required_values(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    a = add_term(client, taxonomy_id, code="A")
    a1 = add_term(client, taxonomy_id, code="A1", parent_id=str(a))
    path = f"/taxonomies/{taxonomy_id}/versions/1/terms/{a}"
    assert client.patch(path, json={"parent_id": str(a1)}).status_code == 422
    assert client.patch(path, json={"code": None}).status_code == 422
    assert client.patch(path, json={"position": None}).status_code == 422
    assert client.patch(path, json={"fields": None}).status_code == 422
    assert client.patch(path, json={}).status_code == 200
    assert _term(client, taxonomy_id, "A1")["parent_id"] == str(a)


def test_delete_a_term_and_its_subtree(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    a = add_term(client, taxonomy_id, code="A")
    a1 = add_term(client, taxonomy_id, code="A1", parent_id=str(a))
    add_term(client, taxonomy_id, code="A11", parent_id=str(a1))
    add_term(client, taxonomy_id, code="B")
    path = f"/taxonomies/{taxonomy_id}/versions/1/terms"
    assert client.delete(f"{path}/{a}").status_code == 204
    content = client.get(f"/taxonomies/{taxonomy_id}/versions/1").json()
    assert [(t["code"], t["children"]) for t in content["terms"]] == [("B", [])]
    assert client.delete(f"{path}/{a}").status_code == 404
    assert client.patch(f"{path}/{a1}", json={"code": "Z"}).status_code == 404


def test_terms_of_an_unknown_version_are_404(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    term = add_term(client, taxonomy_id, code="A")
    assert (
        client.post(f"/taxonomies/{taxonomy_id}/versions/2/terms", json={"code": "B"}).status_code
        == 404
    )
    other = create(client, slug="other")["taxonomy"]["id"]
    assert (
        client.patch(f"/taxonomies/{other}/versions/1/terms/{term}", json={"code": "Z"}).status_code
        == 404
    )


@pytest.mark.parametrize("status", ["in_validation", "validated"])
def test_writing_to_a_non_draft_version_is_refused(
    client: TestClient, container: Container, status: str
) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    a = add_term(client, taxonomy_id, code="A")
    if status == "validated":
        _validate(client, container, taxonomy_id, 1)
    else:
        _submit(client, container, taxonomy_id, 1)
    path = f"/taxonomies/{taxonomy_id}/versions/1/terms"
    before = client.get(f"/taxonomies/{taxonomy_id}/versions/1").json()

    assert client.post(path, json={"code": "B"}).status_code == 409
    assert client.patch(f"{path}/{a}", json={"code": "Z"}).status_code == 409
    assert client.delete(f"{path}/{a}").status_code == 409
    after = client.get(f"/taxonomies/{taxonomy_id}/versions/1").json()
    assert after == before
    assert after["status"] == status


def test_required_signatures_is_set_on_creation(client: TestClient) -> None:
    assert create(client, required_signatures=3)["taxonomy"]["required_signatures"] == 3
    response = client.post(
        "/taxonomies",
        json={"name": "T", "content_owner_team_id": TEAM, "required_signatures": 0},
    )
    assert response.status_code == 422
