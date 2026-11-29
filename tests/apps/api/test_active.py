from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.apps.api.conftest import TEAM, add_term, create
from tests.support import OID, bearer

MALLORY = "mallory-oid"


def _validated_versions(client: TestClient, membership: InMemoryMembership, count: int) -> str:
    """A taxonomy with `count` validated versions (version n holds the term Vn only) and no
    open one."""
    membership.grant(OID, UUID(TEAM))
    tid: str = create(client)["taxonomy"]["id"]
    for number in range(1, count + 1):
        if number > 1:
            opened = client.post(f"/taxonomies/{tid}/drafts", json={"copy_from_version": 1})
            assert opened.status_code == 201
            copied = opened.json()["terms"][0]["id"]
            assert (
                client.delete(f"/taxonomies/{tid}/versions/{number}/terms/{copied}").status_code
                == 204
            )
        add_term(client, tid, number, code=f"V{number}")
        submitted = client.post(f"/taxonomies/{tid}/versions/{number}/submit")
        assert submitted.json()["status"] == "validated", submitted.text
    return tid


def _activate(client: TestClient, tid: str, version: int | None, oid: str = OID) -> Any:
    return client.post(f"/taxonomies/{tid}/active", json={"version": version}, headers=bearer(oid))


def _active_codes(client: TestClient, tid: str) -> list[str]:
    response = client.get(f"/taxonomies/{tid}/active")
    assert response.status_code == 200, response.text
    return [t["code"] for t in response.json()["terms"]]


def test_a_validated_version_is_set_active(
    client: TestClient, membership: InMemoryMembership
) -> None:
    tid = _validated_versions(client, membership, 1)
    response = _activate(client, tid, 1)
    assert response.status_code == 200, response.text
    v1 = client.get(f"/taxonomies/{tid}/versions").json()["items"][0]
    assert response.json()["active_version_id"] == v1["id"]
    assert _active_codes(client, tid) == ["V1"]


def test_promote_then_roll_back(client: TestClient, membership: InMemoryMembership) -> None:
    tid = _validated_versions(client, membership, 2)
    _activate(client, tid, 2)
    assert _active_codes(client, tid) == ["V2"]
    assert _activate(client, tid, 1).status_code == 200
    assert _active_codes(client, tid) == ["V1"]


def test_the_active_version_can_be_cleared(
    client: TestClient, membership: InMemoryMembership
) -> None:
    tid = _validated_versions(client, membership, 1)
    _activate(client, tid, 1)
    cleared = _activate(client, tid, None)
    assert cleared.status_code == 200
    assert cleared.json()["active_version_id"] is None
    assert client.get(f"/taxonomies/{tid}/active").status_code == 404


def test_a_draft_or_a_version_in_validation_cannot_be_active(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(OID, UUID(TEAM))
    tid = create(client, required_signatures=2)["taxonomy"]["id"]
    assert _activate(client, tid, 1).status_code == 409  # draft
    client.post(f"/taxonomies/{tid}/versions/1/submit")
    assert _activate(client, tid, 1).status_code == 409  # in validation
    assert client.get(f"/taxonomies/{tid}").json()["active_version_id"] is None
    assert _activate(client, tid, 5).status_code == 404


def test_setting_active_needs_cover(client: TestClient, membership: InMemoryMembership) -> None:
    tid = _validated_versions(client, membership, 1)
    assert _activate(client, tid, 1, oid=MALLORY).status_code == 403
    assert client.get(f"/taxonomies/{tid}").json()["active_version_id"] is None
    assert _activate(client, str(uuid4()), 1).status_code == 404


def test_a_deprecated_version_cannot_be_set_active(
    client: TestClient, membership: InMemoryMembership
) -> None:
    tid = _validated_versions(client, membership, 2)
    response = client.post(f"/taxonomies/{tid}/versions/1/deprecate")
    assert response.status_code == 200, response.text
    assert response.json()["deprecated_at"] is not None
    assert response.json()["status"] == "validated"
    assert _activate(client, tid, 1).status_code == 409
    listed = client.get(f"/taxonomies/{tid}/versions").json()["items"]
    assert [v["deprecated_at"] is not None for v in listed] == [True, False]


def test_the_active_version_is_deprecated_only_after_moving_the_pointer(
    client: TestClient, membership: InMemoryMembership
) -> None:
    tid = _validated_versions(client, membership, 2)
    _activate(client, tid, 1)
    assert client.post(f"/taxonomies/{tid}/versions/1/deprecate").status_code == 409
    _activate(client, tid, 2)
    assert client.post(f"/taxonomies/{tid}/versions/1/deprecate").status_code == 200
    assert _active_codes(client, tid) == ["V2"]


def test_only_a_validated_version_is_deprecated(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(OID, UUID(TEAM))
    tid = create(client)["taxonomy"]["id"]
    assert client.post(f"/taxonomies/{tid}/versions/1/deprecate").status_code == 409
    assert client.post(f"/taxonomies/{tid}/versions/9/deprecate").status_code == 404


def test_deprecating_needs_cover(client: TestClient, membership: InMemoryMembership) -> None:
    tid = _validated_versions(client, membership, 1)
    path = f"/taxonomies/{tid}/versions/1/deprecate"
    assert client.post(path, headers=bearer(MALLORY)).status_code == 403
    assert client.get(f"/taxonomies/{tid}/versions").json()["items"][0]["deprecated_at"] is None


def test_governance_routes_need_a_token(anonymous: TestClient) -> None:
    some = "00000000-0000-4000-8000-000000000000"
    assert anonymous.post(f"/taxonomies/{some}/active", json={"version": 1}).status_code == 401
    assert anonymous.post(f"/taxonomies/{some}/versions/1/deprecate").status_code == 401
