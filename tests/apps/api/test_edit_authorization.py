"""Editing (opening a draft, changing its terms) is for the members of the content owner
team only: the caller must cover the taxonomy's team for its countries, the same coverage
check as signing. Reads are not gated; the detail read says whether the caller may edit."""

from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from config.container import Container
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.apps.api.conftest import TEAM, create, through_validation
from tests.support import OID, bearer

TEAM_ID = UUID(TEAM)
MALLORY, BOB = "mallory-oid", "bob-oid"


def _taxonomy(
    client: TestClient, membership: InMemoryMembership, **overrides: Any
) -> tuple[str, str]:
    """A taxonomy (countries ML) with a root term, edited by OID (covering)."""
    membership.grant(OID, TEAM_ID)
    tid: str = create(client, **overrides)["taxonomy"]["id"]
    added = client.post(f"/taxonomies/{tid}/versions/1/terms", json={"code": "A"})
    assert added.status_code == 201, added.text
    term: str = added.json()["id"]
    return tid, term


def _edits(tid: str, term: str) -> list[tuple[str, str, dict[str, Any] | None]]:
    terms = f"/taxonomies/{tid}/versions/1/terms"
    return [
        ("POST", f"/taxonomies/{tid}/drafts", {"copy_from_version": 1}),
        ("POST", terms, {"code": "B"}),
        ("PATCH", f"{terms}/{term}", {"fields": [{"key": "label", "value": "x"}]}),
        ("PATCH", f"{terms}/{term}", {"position": 4}),
        ("PATCH", f"{terms}/{term}", {"parent_id": None}),
        ("DELETE", f"{terms}/{term}", None),
    ]


def _send(client: TestClient, method: str, path: str, body: dict[str, Any] | None, oid: str) -> Any:
    return client.request(method, path, json=body, headers=bearer(oid))


def _state(client: TestClient, tid: str) -> Any:
    return (
        client.get(f"/taxonomies/{tid}/versions").json(),
        client.get(f"/taxonomies/{tid}/versions/1").json(),
    )


@pytest.mark.parametrize("who", ["another team", "other countries", "nobody"])
def test_a_caller_not_covering_the_team_cannot_edit(
    client: TestClient, membership: InMemoryMembership, who: str
) -> None:
    tid, term = _taxonomy(client, membership)
    if who == "another team":
        membership.grant(MALLORY, UUID(int=7))
    elif who == "other countries":
        membership.grant(MALLORY, TEAM_ID, countries={"SN"})
    before = _state(client, tid)
    for method, path, body in _edits(tid, term):
        response = _send(client, method, path, body, MALLORY)
        assert response.status_code == 403, (method, path, response.text)
        assert MALLORY in response.json()["detail"]
    assert _state(client, tid) == before


def test_a_covering_caller_edits(client: TestClient, membership: InMemoryMembership) -> None:
    tid, term = _taxonomy(client, membership)
    membership.grant(BOB, TEAM_ID, countries={"ML", "SN"})
    terms = f"/taxonomies/{tid}/versions/1/terms"
    assert _send(client, "POST", terms, {"code": "B"}, BOB).status_code == 201
    patched = _send(client, "PATCH", f"{terms}/{term}", {"position": 4}, BOB)
    assert patched.status_code == 200
    assert _send(client, "DELETE", f"{terms}/{term}", None, BOB).status_code == 204


def test_coverage_is_checked_before_the_version_state(
    client: TestClient, container: Container, membership: InMemoryMembership
) -> None:
    """A non-covering caller learns nothing about the version: 403, not 409."""
    tid, term = _taxonomy(client, membership)
    through_validation(client, container, tid, 1, complete=True)
    for method, path, body in _edits(tid, term)[1:]:
        assert _send(client, method, path, body, MALLORY).status_code == 403
        assert _send(client, method, path, body, OID).status_code == 409


def test_an_every_country_taxonomy_needs_every_country_coverage(
    client: TestClient, membership: InMemoryMembership
) -> None:
    """The coverage rule for empty countries, as for signing (here the in-memory one)."""
    tid, _ = _taxonomy(client, membership, countries=[])
    membership.grant(BOB, TEAM_ID, countries={"ML"})
    terms = f"/taxonomies/{tid}/versions/1/terms"
    assert _send(client, "POST", terms, {"code": "B"}, BOB).status_code == 403
    membership.grant(BOB, TEAM_ID)
    assert _send(client, "POST", terms, {"code": "B"}, BOB).status_code == 201


def test_reads_are_not_gated(client: TestClient, membership: InMemoryMembership) -> None:
    tid, _ = _taxonomy(client, membership)
    for path in (
        "/taxonomies",
        f"/taxonomies/{tid}",
        f"/taxonomies/{tid}/versions",
        f"/taxonomies/{tid}/versions/1",
    ):
        assert client.get(path, headers=bearer(MALLORY)).status_code == 200, path


def test_the_detail_read_says_whether_the_caller_may_edit(
    client: TestClient, membership: InMemoryMembership
) -> None:
    tid, _ = _taxonomy(client, membership)
    mine = client.get(f"/taxonomies/{tid}")
    assert mine.status_code == 200
    assert mine.json()["can_edit"] is True
    assert mine.json()["id"] == tid
    theirs = client.get(f"/taxonomies/{tid}", headers=bearer(MALLORY))
    assert theirs.json()["can_edit"] is False
    membership.grant(MALLORY, TEAM_ID, countries={"SN"})
    assert client.get(f"/taxonomies/{tid}", headers=bearer(MALLORY)).json()["can_edit"] is False
    # Not on the list: no coverage call per item.
    assert "can_edit" not in client.get("/taxonomies").json()["items"][0]
    assert client.get(f"/taxonomies/{UUID(int=1)}").status_code == 404


# Creating a taxonomy: the creator covers the team and countries they assign.


def _create_as(client: TestClient, oid: str, **overrides: Any) -> Any:
    body: dict[str, Any] = {
        "slug": "created",
        "name": "Created",
        "countries": ["ML"],
        "content_owner_team_id": TEAM,
    }
    body.update(overrides)
    return client.post("/taxonomies", json=body, headers=bearer(oid))


def _slugs(client: TestClient) -> list[str]:
    return [t["slug"] for t in client.get("/taxonomies").json()["items"]]


def test_a_creator_covering_the_team_and_countries_creates(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(BOB, TEAM_ID, countries={"ML"})
    response = _create_as(client, BOB, countries=["ml", "CI"])
    assert response.status_code == 201, response.text
    assert response.json()["draft"]["author_oid"] == BOB
    assert _slugs(client) == ["created"]


@pytest.mark.parametrize("who", ["another team", "other countries", "nobody"])
def test_a_creator_not_covering_the_team_is_refused_and_nothing_is_created(
    client: TestClient, membership: InMemoryMembership, who: str
) -> None:
    if who == "another team":
        membership.grant(MALLORY, UUID(int=7))
    elif who == "other countries":
        membership.grant(MALLORY, TEAM_ID, countries={"SN"})
    response = _create_as(client, MALLORY)
    assert response.status_code == 403, response.text
    assert MALLORY in response.json()["detail"]
    assert _slugs(client) == []


def test_creating_an_every_country_taxonomy_needs_every_country_coverage(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(BOB, TEAM_ID, countries={"ML"})
    assert _create_as(client, BOB, countries=[]).status_code == 403
    assert _slugs(client) == []
    membership.grant(BOB, TEAM_ID)
    assert _create_as(client, BOB, countries=[]).status_code == 201
