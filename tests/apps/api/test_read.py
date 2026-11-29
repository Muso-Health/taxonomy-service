from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from config.container import Container
from taxonomy.application.ports.persistence import Repositories
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.apps.api.conftest import TEAM, add_term, create, in_store, through_validation
from tests.support import OID
from tests.taxonomy.domain.builders import a_taxonomy, a_version

MISSING = "00000000-0000-4000-8000-000000000000"


def test_list_and_filter_by_country_and_slug(client: TestClient) -> None:
    create(client, slug="mali", name="Mali", countries=["ML"])
    create(client, slug="both", name="Both", countries=["ml", "CI"])
    create(client, slug="all", name="All", countries=[])

    def slugs(**params: str) -> list[str]:
        response = client.get("/taxonomies", params=params)
        assert response.status_code == 200
        return [t["slug"] for t in response.json()["items"]]

    assert slugs() == ["all", "both", "mali"]
    assert slugs(country="CI") == ["all", "both"]
    assert slugs(country="ml") == ["all", "both", "mali"]
    assert slugs(slug="both") == ["both"]
    assert slugs(slug="nothing") == []
    assert client.get("/taxonomies", params={"country": "Mali"}).status_code == 422


def test_the_list_carries_each_taxonomys_versions_and_active_number(
    client: TestClient, container: Container, membership: InMemoryMembership
) -> None:
    """What the editor's list needs in one call: the metadata, the active version's number
    and every version with its status."""
    first = create(client, slug="first", name="First")["taxonomy"]
    create(client, slug="second", name="Second", countries=[])
    _validate_v1(client, container, first["id"])
    membership.grant(OID, UUID(TEAM))
    assert client.post(f"/taxonomies/{first['id']}/active", json={"version": 1}).status_code == 200
    assert client.post(f"/taxonomies/{first['id']}/drafts", json={}).status_code == 201

    response = client.get("/taxonomies")
    assert response.status_code == 200
    items = {t["slug"]: t for t in response.json()["items"]}
    listed = items["first"]
    assert (listed["id"], listed["name"], listed["countries"]) == (first["id"], "First", ["ML"])
    assert listed["content_owner_team_id"] == TEAM
    assert listed["required_signatures"] == 1
    assert listed["active_version"] == 1
    assert listed["active_version_id"] == listed["versions"][0]["id"]
    assert [(v["version"], v["status"]) for v in listed["versions"]] == [
        (1, "validated"),
        (2, "draft"),
    ]
    other = items["second"]
    assert other["active_version"] is None
    assert [(v["version"], v["status"]) for v in other["versions"]] == [(1, "draft")]


def test_an_in_validation_version_is_read_with_its_tree_by_a_user(
    client: TestClient, container: Container
) -> None:
    """The user routes show every status (the /service read only validated ones)."""
    taxonomy_id = create(client)["taxonomy"]["id"]
    group = add_term(client, taxonomy_id, code="group")
    add_term(client, taxonomy_id, code="other", parent_id=str(group))
    through_validation(client, container, taxonomy_id, 1, complete=False)
    response = client.get(f"/taxonomies/{taxonomy_id}/versions/1")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "in_validation"
    assert [(t["code"], [c["code"] for c in t["children"]]) for t in body["terms"]] == [
        ("group", ["other"])
    ]
    node = body["terms"][0]
    assert {"code", "position", "fields", "children"} <= node.keys()


def test_get_a_taxonomys_metadata(client: TestClient) -> None:
    created = create(client, countries=["CI", "ML"])["taxonomy"]
    response = client.get(f"/taxonomies/{created['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body == {**created, "can_edit": True}
    assert body["countries"] == ["CI", "ML"]
    assert body["active_version_id"] is None
    assert body["content_owner_team_id"] == TEAM
    assert client.get(f"/taxonomies/{MISSING}").status_code == 404
    assert client.get("/taxonomies/not-a-uuid").status_code == 422


def _validate_v1(client: TestClient, container: Container, taxonomy_id: str) -> None:
    through_validation(client, container, taxonomy_id, 1, complete=True)


def test_versions_are_listed_with_their_status(client: TestClient, container: Container) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    _validate_v1(client, container, taxonomy_id)
    opened = client.post(f"/taxonomies/{taxonomy_id}/drafts", json={"copy_from_version": 1})
    assert opened.status_code == 201
    response = client.get(f"/taxonomies/{taxonomy_id}/versions")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [(v["version"], v["status"]) for v in items] == [(1, "validated"), (2, "draft")]
    assert items[0]["validated_at"] is not None and items[1]["validated_at"] is None
    assert client.get(f"/taxonomies/{MISSING}/versions").status_code == 404


def test_a_versions_content_is_its_term_tree(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    fields = [
        {"key": "label", "lang": "fr", "value": "Maladies infectieuses"},
        {"key": "label", "lang": "bm", "value": "Bana"},
        {"key": "definition", "value": "Infections"},
    ]
    a = add_term(client, taxonomy_id, code="A", fields=fields)
    b = add_term(client, taxonomy_id, code="B")
    a2 = add_term(client, taxonomy_id, code="A2", parent_id=str(a), position=2)
    a1 = add_term(client, taxonomy_id, code="A1", parent_id=str(a), position=1)
    a11 = add_term(client, taxonomy_id, code="A11", parent_id=str(a1))

    response = client.get(f"/taxonomies/{taxonomy_id}/versions/1")
    assert response.status_code == 200
    body = response.json()
    assert (body["version"], body["status"], body["taxonomy_id"]) == (1, "draft", taxonomy_id)

    def shape(nodes: list[dict[str, Any]]) -> list[Any]:
        return [(n["code"], n["parent_id"], n["position"], shape(n["children"])) for n in nodes]

    assert shape(body["terms"]) == [
        (
            "A",
            None,
            0,
            [
                ("A1", str(a), 1, [("A11", str(a1), 0, [])]),
                ("A2", str(a), 2, []),
            ],
        ),
        ("B", None, 1, []),
    ]
    root = body["terms"][0]
    assert root["id"] == str(a)
    assert root["fields"] == [
        {"key": "label", "lang": "fr", "value": "Maladies infectieuses"},
        {"key": "label", "lang": "bm", "value": "Bana"},
        {"key": "definition", "lang": None, "value": "Infections"},
    ]
    assert {str(a2), str(b), str(a11)} <= {
        n["id"] for n in [*body["terms"], *root["children"], *root["children"][0]["children"]]
    }
    assert client.get(f"/taxonomies/{taxonomy_id}/versions/2").status_code == 404
    assert client.get(f"/taxonomies/{MISSING}/versions/1").status_code == 404


def test_active_is_404_when_no_version_is_active(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    response = client.get(f"/taxonomies/{taxonomy_id}/active")
    assert response.status_code == 404
    assert client.get(f"/taxonomies/{MISSING}/active").status_code == 404


def test_active_returns_the_active_versions_content(
    client: TestClient, container: Container
) -> None:
    taxonomy = a_taxonomy()
    validated = a_version(taxonomy.id, status=VersionStatus.VALIDATED)
    draft = a_version(taxonomy.id, version=2)
    draft.add_term(id=uuid4(), code="NOT-ACTIVE", parent_id=None, fields=[])

    async def seed(repos: Repositories) -> None:
        # What governance will do later: a validated version, pointed at by the taxonomy.
        validated_with_term = TaxonomyVersion(
            id=validated.id,
            taxonomy_id=taxonomy.id,
            version=1,
            label="2026",
            status=VersionStatus.VALIDATED,
            created_at=validated.created_at,
            validated_at=validated.validated_at,
            validation=validated.validation,
            terms=[Term(id=uuid4(), parent_id=None, code="A", position=0, fields=())],
        )
        taxonomy.active_version_id = validated.id
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(validated_with_term)
        await repos.versions.add(draft)

    in_store(client, container, seed)
    response = client.get(f"/taxonomies/{taxonomy.id}/active")
    assert response.status_code == 200
    body = response.json()
    assert (body["version"], body["status"], body["label"]) == (1, "validated", "2026")
    assert [t["code"] for t in body["terms"]] == ["A"]


def test_unknown_ids_are_404_and_bad_numbers_422(client: TestClient) -> None:
    taxonomy_id = create(client)["taxonomy"]["id"]
    assert client.get(f"/taxonomies/{taxonomy_id}/versions/0").status_code == 404
    assert client.get(f"/taxonomies/{taxonomy_id}/versions/x").status_code == 422
    assert client.get(f"/taxonomies/{uuid4()}/versions/1").status_code == 404
