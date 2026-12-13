from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.apps.api.conftest import TEAM, add_term, create
from tests.support import OID, bearer, sign, valid_claims

TEAM_ID = UUID(TEAM)
ALICE, BOB, MALLORY = "alice-oid", "bob-oid", "mallory-oid"


def _new(client: TestClient, **overrides: Any) -> str:
    taxonomy_id: str = create(client, countries=["ML", "CI"], **overrides)["taxonomy"]["id"]
    return taxonomy_id


def _submit(client: TestClient, tid: str, oid: str = OID, version: int = 1) -> Any:
    return client.post(f"/taxonomies/{tid}/versions/{version}/submit", headers=bearer(oid))


def _sign(client: TestClient, tid: str, oid: str, version: int = 1) -> Any:
    return client.post(f"/taxonomies/{tid}/versions/{version}/signatures", headers=bearer(oid))


def _validation(client: TestClient, tid: str, version: int = 1) -> dict[str, Any]:
    response = client.get(f"/taxonomies/{tid}/versions/{version}/validation")
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def _status(client: TestClient, tid: str, version: int = 1) -> str:
    status: str = client.get(f"/taxonomies/{tid}/versions/{version}").json()["status"]
    return status


def _as(oid: str, **claims: Any) -> dict[str, str]:
    """Headers for `oid` with these name claims (None drops one)."""
    token = sign(valid_claims(oid=oid, exp=4_102_444_800, **claims))
    return {"Authorization": f"Bearer {token}"}


def _signatures(body: dict[str, Any]) -> list[tuple[str, str | None]]:
    return [(s["signer_oid"], s["signer_display_name"]) for s in body["stage"]["signatures"]]


# Submitting


def test_submit_opens_the_validation_with_a_snapshot(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client, required_signatures=2)
    response = _submit(client, tid, ALICE)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["version"], body["status"], body["validated_at"]) == (1, "in_validation", None)
    stage = body["stage"]
    assert stage["role"] == "content_owner"
    assert stage["team_id"] == TEAM
    assert stage["countries"] == ["CI", "ML"]
    assert stage["required_signatures"] == 2
    assert _status(client, tid) == "in_validation"
    assert _validation(client, tid) == body


def test_the_author_auto_signs_when_covering(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(OID, TEAM_ID)
    tid = _new(client, required_signatures=2)  # authored by OID
    body = _submit(client, tid, OID).json()
    assert [s["signer_oid"] for s in body["stage"]["signatures"]] == [OID]
    assert body["status"] == "in_validation"


def test_the_author_does_not_sign_when_not_covering(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client)  # authored by OID, who then no longer covers the team
    membership.revoke(OID, TEAM_ID)
    body = _submit(client, tid, ALICE).json()
    assert body["stage"]["signatures"] == []
    assert body["status"] == "in_validation"


def test_a_covering_author_alone_validates_a_one_signature_taxonomy(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(OID, TEAM_ID)
    tid = _new(client)
    body = _submit(client, tid).json()
    assert body["status"] == "validated"
    assert body["validated_at"] is not None


def test_a_user_not_covering_the_team_cannot_submit(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(MALLORY, uuid4())
    membership.grant(BOB, TEAM_ID, countries={"SN"})
    tid = _new(client)
    assert _submit(client, tid, MALLORY).status_code == 403
    assert _submit(client, tid, BOB).status_code == 403
    assert _status(client, tid) == "draft"
    assert client.get(f"/taxonomies/{tid}/versions/1/validation").status_code == 404


def test_only_a_draft_is_submitted(client: TestClient, membership: InMemoryMembership) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client, required_signatures=2)
    assert _submit(client, tid, ALICE).status_code == 200
    assert _submit(client, tid, ALICE).status_code == 409
    assert _submit(client, tid, ALICE, version=2).status_code == 404
    assert _submit(client, str(uuid4()), ALICE).status_code == 404


# Signing


def test_signatures_count_until_the_version_is_validated(
    client: TestClient, membership: InMemoryMembership
) -> None:
    for oid in (ALICE, BOB):
        membership.grant(oid, TEAM_ID, countries={"ML"})
    tid = _new(client, required_signatures=2)
    a = add_term(client, tid, code="A")
    membership.revoke(OID, TEAM_ID)  # the author does not auto-sign
    _submit(client, tid, ALICE)

    first = _sign(client, tid, ALICE)
    assert first.status_code == 200, first.text
    assert [s["signer_oid"] for s in first.json()["stage"]["signatures"]] == [ALICE]
    assert first.json()["status"] == "in_validation"

    second = _sign(client, tid, BOB).json()
    assert [s["signer_oid"] for s in second["stage"]["signatures"]] == [ALICE, BOB]
    assert second["status"] == "validated"
    assert second["validated_at"] is not None

    # Validated is immutable, even for a member of the team.
    terms = f"/taxonomies/{tid}/versions/1/terms"
    alice = bearer(ALICE)
    assert client.post(terms, json={"code": "B"}, headers=alice).status_code == 409
    assert client.patch(f"{terms}/{a}", json={"position": 2}, headers=alice).status_code == 409
    assert client.delete(f"{terms}/{a}", headers=alice).status_code == 409
    assert _sign(client, tid, ALICE).status_code == 409


def test_a_non_covering_signer_is_403(client: TestClient, membership: InMemoryMembership) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client)
    membership.revoke(OID, TEAM_ID)  # the author does not auto-sign
    _submit(client, tid, ALICE)
    assert _sign(client, tid, MALLORY).status_code == 403
    assert _validation(client, tid)["stage"]["signatures"] == []


def test_a_second_signature_by_the_same_user_is_refused(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client, required_signatures=3)
    membership.revoke(OID, TEAM_ID)  # the author does not auto-sign
    _submit(client, tid, ALICE)
    assert _sign(client, tid, ALICE).status_code == 200
    assert _sign(client, tid, ALICE).status_code == 409
    assert len(_validation(client, tid)["stage"]["signatures"]) == 1


def test_signing_a_version_not_in_validation_is_refused_first(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client)
    assert _sign(client, tid, ALICE).status_code == 409
    # Even for a non-covering user: the status rule comes before the membership rule.
    assert _sign(client, tid, MALLORY).status_code == 409
    assert _sign(client, tid, ALICE, version=7).status_code == 404


def test_validation_reads_need_a_token_and_a_submitted_version(
    client: TestClient, anonymous: TestClient
) -> None:
    tid = _new(client)
    assert client.get(f"/taxonomies/{tid}/versions/1/validation").status_code == 404
    assert anonymous.get(f"/taxonomies/{tid}/versions/1/validation").status_code == 401
    assert anonymous.post(f"/taxonomies/{tid}/versions/1/submit").status_code == 401
    assert anonymous.post(f"/taxonomies/{tid}/versions/1/signatures").status_code == 401


# Guards while in validation


def _patch(client: TestClient, tid: str, body: dict[str, Any], oid: str = ALICE) -> Any:
    return client.patch(f"/taxonomies/{tid}", json=body, headers=bearer(oid))


def test_team_and_countries_cannot_change_while_in_validation(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client, required_signatures=2)
    _submit(client, tid, ALICE)
    assert _patch(client, tid, {"content_owner_team_id": str(uuid4())}).status_code == 409
    assert _patch(client, tid, {"countries": ["SN"]}).status_code == 409
    taxonomy = client.get(f"/taxonomies/{tid}").json()
    assert (taxonomy["content_owner_team_id"], taxonomy["countries"]) == (TEAM, ["CI", "ML"])
    # Unchanged values and other metadata are fine.
    renamed = _patch(client, tid, {"name": "ICD-11", "countries": ["ci", "ML"]})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "ICD-11"


def test_team_and_countries_change_when_no_validation_is_open(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client)
    other = str(uuid4())
    response = _patch(
        client,
        tid,
        {
            "content_owner_team_id": other,
            "countries": [],
            "required_signatures": 2,
            "description": "New",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["content_owner_team_id"], body["countries"], body["required_signatures"]) == (
        other,
        [],
        2,
    )
    assert (body["slug"], body["description"]) == ("icd-10", "New")
    # Alice no longer covers the (new) owner team.
    assert _patch(client, tid, {"name": "X"}).status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"name": None},
        {"countries": None},
        {"countries": ["MLI"]},
        {"required_signatures": 0},
        {"content_owner_team_id": None},
        {"unknown": 1},
        {"slug": "other"},
        {"slug": None},
    ],
)
def test_invalid_taxonomy_changes_are_422(
    client: TestClient, membership: InMemoryMembership, body: dict[str, Any]
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client)
    assert _patch(client, tid, body).status_code == 422


def test_changing_a_taxonomy_needs_cover_and_existence(
    client: TestClient, membership: InMemoryMembership
) -> None:
    tid = _new(client)
    assert _patch(client, tid, {"name": "X"}, oid=MALLORY).status_code == 403
    membership.grant(ALICE, TEAM_ID)
    assert _patch(client, str(uuid4()), {"name": "X"}).status_code == 404


def test_the_slug_cannot_change(client: TestClient, membership: InMemoryMembership) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client)
    assert _patch(client, tid, {"slug": "renamed", "name": "X"}).status_code == 422
    found = client.get(f"/taxonomies/{tid}").json()
    assert (found["slug"], found["name"]) == ("icd-10", "ICD-10")


# Signer names: from the validated token, name first, then preferred_username, else null.


def _created_by(client: TestClient, headers: dict[str, str], **overrides: Any) -> str:
    body = {
        "slug": "t",
        "name": "T",
        "countries": ["ML", "CI"],
        "content_owner_team_id": TEAM,
        **overrides,
    }
    response = client.post("/taxonomies", json=body, headers=headers)
    assert response.status_code == 201, response.text
    taxonomy_id: str = response.json()["taxonomy"]["id"]
    return taxonomy_id


def test_signatures_record_the_signer_display_name(
    client: TestClient, membership: InMemoryMembership
) -> None:
    for oid in (ALICE, BOB):
        membership.grant(oid, TEAM_ID)
    tid = _created_by(client, _as(OID, name="Olivia Author"), required_signatures=3)
    submitted = _submit(client, tid)
    assert submitted.status_code == 200, submitted.text
    assert _signatures(submitted.json()) == [(OID, "Olivia Author")]

    url = f"/taxonomies/{tid}/versions/1/signatures"
    alice = _as(ALICE, name=None, preferred_username="alice@example.org")
    assert client.post(url, headers=alice).status_code == 200
    final = client.post(url, headers=_as(BOB, name=None))
    assert final.status_code == 200, final.text
    expected = [(OID, "Olivia Author"), (ALICE, "alice@example.org"), (BOB, None)]
    assert _signatures(final.json()) == expected
    assert _signatures(_validation(client, tid)) == expected


def test_the_human_name_is_preferred_and_blank_claims_are_ignored(
    client: TestClient, membership: InMemoryMembership
) -> None:
    for oid in (ALICE, BOB):
        membership.grant(oid, TEAM_ID)
    tid = _new(client, required_signatures=3)
    _submit(client, tid)
    url = f"/taxonomies/{tid}/versions/1/signatures"
    both = _as(ALICE, name="Alice Doe", preferred_username="alice@example.org")
    blank = _as(BOB, name="  ", preferred_username=" bob@example.org ")
    assert client.post(url, headers=both).status_code == 200
    assert client.post(url, headers=blank).status_code == 200
    assert _signatures(_validation(client, tid))[1:] == [
        (ALICE, "Alice Doe"),
        (BOB, "bob@example.org"),
    ]


def test_the_author_signature_carries_the_author_name_whoever_submits(
    client: TestClient, membership: InMemoryMembership
) -> None:
    """The name is recorded when the draft is opened, not read from the submitter's token."""
    membership.grant(ALICE, TEAM_ID)
    tid = _created_by(
        client, _as(OID, name=None, preferred_username="olivia@example.org"), required_signatures=2
    )
    draft = client.get(f"/taxonomies/{tid}/versions/1").json()
    assert (draft["author_oid"], draft["author_display_name"]) == (OID, "olivia@example.org")
    response = client.post(
        f"/taxonomies/{tid}/versions/1/submit", headers=_as(ALICE, name="Alice Doe")
    )
    assert response.status_code == 200, response.text
    assert _signatures(response.json()) == [(OID, "olivia@example.org")]


def test_the_author_signature_ignores_the_authors_token_at_submit(
    client: TestClient,
) -> None:
    tid = _created_by(client, _as(OID, name="Olivia Author"), required_signatures=2)
    response = client.post(f"/taxonomies/{tid}/versions/1/submit", headers=_as(OID, name="Other"))
    assert _signatures(response.json()) == [(OID, "Olivia Author")]


def test_an_opened_draft_records_its_author_name_for_the_signature(
    client: TestClient, membership: InMemoryMembership
) -> None:
    membership.grant(ALICE, TEAM_ID)
    tid = _new(client)  # version 1, required 1: validated by the author at submit
    _submit(client, tid)
    opened = client.post(
        f"/taxonomies/{tid}/drafts",
        json={"copy_from_version": 1},
        headers=_as(ALICE, name="Alice Doe"),
    )
    assert opened.status_code == 201, opened.text
    assert (opened.json()["author_oid"], opened.json()["author_display_name"]) == (
        ALICE,
        "Alice Doe",
    )
    response = client.post(f"/taxonomies/{tid}/versions/2/submit", headers=_as(OID, name="Oli"))
    assert response.status_code == 200, response.text
    assert _signatures(response.json()) == [(ALICE, "Alice Doe")]


def test_an_author_without_a_name_signs_with_none(client: TestClient) -> None:
    tid = _created_by(client, _as(OID, name=None), required_signatures=2)
    response = client.post(f"/taxonomies/{tid}/versions/1/submit", headers=_as(OID, name="Late"))
    assert _signatures(response.json()) == [(OID, None)]
