"""GET /own-instructions/{key}/versions/{version}/validation, mirroring the aggregate's
validation read."""

from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient

from config.container import Container
from taxonomy.application.ports.persistence import Repositories
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.apps.api.conftest import TEAM, in_store
from tests.apps.api.test_own_instructions import KEY, V1, created
from tests.support import OID, bearer, sign, valid_claims

TEAM_ID = UUID(TEAM)
ALICE, BOB, MALLORY = "alice-oid", "bob-oid", "mallory-oid"
VALIDATION = f"{V1}/validation"


def _as(oid: str, **claims: Any) -> dict[str, str]:
    """Headers for `oid` with these name claims (None drops one)."""
    token = sign(valid_claims(oid=oid, exp=4_102_444_800, **claims))
    return {"Authorization": f"Bearer {token}"}


def _requiring(client: TestClient, container: Container, signatures: int) -> None:
    async def change(repos: Repositories) -> None:
        aggregate = await repos.own_instructions.get(KEY)
        assert aggregate is not None
        aggregate.required_signatures = signatures
        await repos.own_instructions.save(aggregate)

    in_store(client, container, change)


def _validation(client: TestClient, headers: dict[str, str] | None = None) -> dict[str, Any]:
    response = client.get(VALIDATION, headers=headers)
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def _signatures(body: dict[str, Any]) -> list[tuple[str, str | None]]:
    return [(s["signer_oid"], s["signer_display_name"]) for s in body["stage"]["signatures"]]


def test_a_validation_read_needs_a_token_and_a_submitted_version(
    client: TestClient, anonymous: TestClient
) -> None:
    created(client)
    missing = client.get(VALIDATION)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "version 1 has not been submitted for validation"
    assert anonymous.get(VALIDATION).status_code == 401
    assert anonymous.get(VALIDATION, headers={"X-Api-Key": "k"}).status_code == 401


def test_submit_opens_the_validation_and_the_read_shows_its_snapshot(
    client: TestClient, container: Container
) -> None:
    created(client)
    _requiring(client, container, 2)
    submitted = client.post(f"{V1}/submit")
    assert submitted.status_code == 200, submitted.text
    found = _validation(client)
    assert found == submitted.json()
    assert (found["own_instructions_key"], found["version"]) == (KEY, 1)
    assert (found["status"], found["validated_at"]) == ("in_validation", None)
    stage = found["stage"]
    assert (stage["role"], stage["team_id"], stage["required_signatures"]) == (
        "content_owner",
        TEAM,
        2,
    )
    assert "countries" not in stage
    assert [s["signer_oid"] for s in stage["signatures"]] == [OID]


def test_any_valid_token_reads_without_covering_the_team(client: TestClient) -> None:
    created(client)
    submitted = client.post(f"{V1}/submit").json()
    assert submitted["status"] == "validated"
    assert _validation(client, bearer(MALLORY)) == submitted


def test_a_refused_submit_leaves_no_validation(client: TestClient) -> None:
    created(client)
    assert client.post(f"{V1}/submit", headers=bearer(MALLORY)).status_code == 403
    assert client.get(VALIDATION).status_code == 404


def test_refused_signatures_leave_the_validation_unchanged(
    client: TestClient, container: Container, membership: InMemoryMembership
) -> None:
    created(client)
    _requiring(client, container, 3)
    client.post(f"{V1}/submit")
    before = _validation(client)
    assert client.post(f"{V1}/signatures").status_code == 409
    assert client.post(f"{V1}/signatures", headers=bearer(MALLORY)).status_code == 403
    assert _validation(client) == before
    membership.grant(ALICE, TEAM_ID)
    signed = client.post(f"{V1}/signatures", headers=bearer(ALICE)).json()
    assert client.post(f"{V1}/signatures", headers=bearer(ALICE)).status_code == 409
    assert _validation(client) == signed
    assert [s for s, _ in _signatures(signed)] == [OID, ALICE]


def test_signatures_read_back_with_the_signer_display_name(
    client: TestClient, container: Container, membership: InMemoryMembership
) -> None:
    for oid in (ALICE, BOB):
        membership.grant(oid, TEAM_ID)
    response = client.post(
        "/own-instructions",
        json={"key": KEY, "name": "Entities", "content_owner_team_id": TEAM},
        headers=_as(OID, name="Olivia Author"),
    )
    assert response.status_code == 201, response.text
    assert client.patch(V1, json={"body": "cough: toux"}).status_code == 200
    _requiring(client, container, 3)
    client.post(f"{V1}/submit")
    url = f"{V1}/signatures"
    alice = _as(ALICE, name=None, preferred_username="alice@example.org")
    assert client.post(url, headers=alice).status_code == 200
    final = client.post(url, headers=_as(BOB, name=None))
    assert final.json()["status"] == "validated", final.text
    expected = [(OID, "Olivia Author"), (ALICE, "alice@example.org"), (BOB, None)]
    assert _signatures(_validation(client)) == expected


def test_the_human_name_is_preferred_and_blank_claims_are_ignored(
    client: TestClient, container: Container, membership: InMemoryMembership
) -> None:
    for oid in (ALICE, BOB):
        membership.grant(oid, TEAM_ID)
    created(client)
    _requiring(client, container, 3)
    client.post(f"{V1}/submit")
    url = f"{V1}/signatures"
    both = _as(ALICE, name="Alice Doe", preferred_username="alice@example.org")
    blank = _as(BOB, name="  ", preferred_username=" bob@example.org ")
    assert client.post(url, headers=both).status_code == 200
    assert client.post(url, headers=blank).status_code == 200
    assert _signatures(_validation(client))[1:] == [
        (ALICE, "Alice Doe"),
        (BOB, "bob@example.org"),
    ]
