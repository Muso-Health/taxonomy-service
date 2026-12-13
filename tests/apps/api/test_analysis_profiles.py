"""The analysis profile management routes (Entra token, owner-team coverage): the governance
flow, the references checked at submit (409 when incoherent, nothing written) and the digest
of the resolved content stored by the validating signature."""

from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.app import create_app
from config.container import Container
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.apps.api.conftest import AUTH, TEAM, entra_verifier
from tests.apps.api.profile_support import (
    EXPECTED_DIGEST,
    REFERENCES,
    seed_pieces,
    seed_pieces_async,
)
from tests.support import OID, bearer

MALLORY, SIGNER = "mallory-oid", "signer-oid"
KEY = "default"
V1 = f"/analysis-profiles/{KEY}/versions/1"


def new(**overrides: Any) -> dict[str, Any]:
    body = {
        "key": KEY,
        "name": "Default",
        "content_owner_team_id": TEAM,
        "references": REFERENCES,
    }
    return {**body, **overrides}


def created(client: TestClient, **overrides: Any) -> dict[str, Any]:
    response = client.post("/analysis-profiles", json=new(**overrides))
    assert response.status_code == 201, response.text
    found: dict[str, Any] = response.json()
    return found


def detail(client: TestClient, oid: str = OID) -> dict[str, Any]:
    response = client.get(f"/analysis-profiles/{KEY}", headers=bearer(oid))
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def activate(client: TestClient, version: int | None) -> Any:
    return client.post(f"/analysis-profiles/{KEY}/active", json={"version": version})


@pytest.fixture
def seeded(client: TestClient) -> TestClient:
    seed_pieces(client)
    return client


def test_the_whole_governance_flow(seeded: TestClient) -> None:
    client = seeded
    made = created(client, references=None)
    profile, draft = made["analysis_profile"], made["draft"]
    assert (profile["key"], profile["active_version_id"], profile["required_signatures"]) == (
        KEY,
        None,
        1,
    )
    assert "countries" not in profile
    assert (draft["version"], draft["status"], draft["references"], draft["digest"]) == (
        1,
        "draft",
        None,
        None,
    )
    assert (draft["author_oid"], draft["author_display_name"]) == (OID, "Test User")

    edited = client.patch(V1, json={"references": REFERENCES})
    assert (edited.status_code, edited.json()["references"]) == (200, REFERENCES)

    submitted = client.post(f"{V1}/submit")
    assert submitted.status_code == 200, submitted.text
    validation = submitted.json()
    assert (validation["analysis_profile_key"], validation["version"]) == (KEY, 1)
    assert (validation["status"], validation["digest"]) == ("validated", EXPECTED_DIGEST)
    (signature,) = validation["stage"]["signatures"]
    assert signature["signer_oid"] == OID
    assert client.get(f"{V1}/validation").json() == validation

    assert activate(client, 1).json()["active_version_id"] == draft["id"]
    found = detail(client)
    assert (found["active_version"], found["can_edit"]) == (1, True)
    (version,) = found["versions"]
    assert (version["references"], version["digest"]) == (REFERENCES, EXPECTED_DIGEST)
    assert client.post(f"{V1}/deprecate").status_code == 409  # active

    opened = client.post(f"/analysis-profiles/{KEY}/drafts", json={"label": "two"})
    assert opened.status_code == 201, opened.text
    second = opened.json()
    assert (second["version"], second["references"], second["digest"]) == (2, REFERENCES, None)
    v2 = f"/analysis-profiles/{KEY}/versions/2"
    assert client.post(f"{v2}/submit").json()["digest"] == EXPECTED_DIGEST  # same content
    assert activate(client, 2).status_code == 200
    assert client.post(f"{V1}/deprecate").json()["deprecated_at"] is not None
    assert activate(client, 1).status_code == 409  # deprecated
    assert activate(client, None).json()["active_version_id"] is None


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"taxonomy_version": 2}, "taxonomy 'community-feedback' version 2, which is draft"),
        ({"prompt_version": 3}, "prompt 'classify' version 3, which is draft"),
        ({"own_instructions_version": 2}, "own instructions 'entities' version 2, which is draft"),
        ({"taxonomy_slug": "nothing"}, "does not exist"),
        ({"prompt_key": "nothing"}, "does not exist"),
        ({"own_instructions_version": 9}, "does not exist"),
        ({"prompt_version": 2}, "{taxonomy} exactly once"),
    ],
)
def test_incoherent_references_are_a_conflict_and_change_nothing(
    seeded: TestClient, changes: dict[str, Any], message: str
) -> None:
    created(seeded, references={**REFERENCES, **changes})
    before = detail(seeded)
    refused = seeded.post(f"{V1}/submit")
    assert refused.status_code == 409, refused.text
    assert message in refused.json()["detail"]
    assert detail(seeded) == before
    assert seeded.get(f"{V1}/validation").status_code == 404


def test_a_draft_without_references_is_not_submitted(seeded: TestClient) -> None:
    created(seeded, references=None)
    assert seeded.post(f"{V1}/submit").status_code == 422
    assert detail(seeded)["versions"][0]["status"] == "draft"


@pytest.mark.parametrize(
    "references",
    [
        {**REFERENCES, "taxonomy_slug": "Not A Slug"},
        {**REFERENCES, "prompt_key": ""},
        {**REFERENCES, "taxonomy_version": 0},
        {**REFERENCES, "own_instructions_version": -1},
        {k: v for k, v in REFERENCES.items() if k != "prompt_key"},
        {**REFERENCES, "extra": 1},
        {**REFERENCES, "prompt_version": "one"},
    ],
)
def test_malformed_references_are_422(client: TestClient, references: dict[str, Any]) -> None:
    assert client.post("/analysis-profiles", json=new(references=references)).status_code == 422
    assert client.get(f"/analysis-profiles/{KEY}").status_code == 404
    created(client, references=None)
    assert client.patch(V1, json={"references": references}).status_code == 422
    assert detail(client)["versions"][0]["references"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"key": "Bad Key", "name": "N", "content_owner_team_id": TEAM},
        {"key": KEY, "name": " ", "content_owner_team_id": TEAM},
        {"key": KEY, "name": "N"},
        {"key": KEY, "name": "N", "content_owner_team_id": TEAM, "required_signatures": 2},
    ],
)
def test_a_malformed_profile_is_422(client: TestClient, body: dict[str, Any]) -> None:
    assert client.post("/analysis-profiles", json=body).status_code == 422


def test_a_validated_version_refuses_every_change(seeded: TestClient) -> None:
    created(seeded)
    assert seeded.post(f"{V1}/submit").status_code == 200
    assert seeded.patch(V1, json={"references": REFERENCES}).status_code == 409
    assert seeded.post(f"{V1}/submit").status_code == 409
    assert seeded.post(f"{V1}/signatures").status_code == 409


def test_the_key_is_unique_and_unknown_profiles_are_404(client: TestClient) -> None:
    created(client)
    assert client.post("/analysis-profiles", json=new()).status_code == 409
    assert client.get("/analysis-profiles/other").status_code == 404
    assert client.post("/analysis-profiles/default/versions/9/submit").status_code == 404
    opened = client.post(f"/analysis-profiles/{KEY}/drafts", json={})
    assert opened.status_code == 409 and opened.json()["open_version"]["version"] == 1


def test_a_waiting_version_is_signed_and_the_signature_stores_the_digest(
    seeded: TestClient, membership: InMemoryMembership
) -> None:
    created(seeded)
    membership.revoke(OID, UUID(TEAM))
    membership.grant(SIGNER, UUID(TEAM))
    pending = seeded.post(f"{V1}/submit", headers=bearer(SIGNER))
    assert pending.status_code == 200, pending.text
    assert (pending.json()["status"], pending.json()["digest"]) == ("in_validation", None)
    assert seeded.post(f"{V1}/signatures", headers=bearer(MALLORY)).status_code == 403
    signed = seeded.post(f"{V1}/signatures", headers=bearer(SIGNER))
    assert signed.status_code == 200, signed.text
    assert (signed.json()["status"], signed.json()["digest"]) == ("validated", EXPECTED_DIGEST)


WRITES = [
    ("PATCH", V1, {"references": REFERENCES}),
    ("POST", f"{V1}/submit", None),
    ("POST", f"/analysis-profiles/{KEY}/drafts", {"copy_from_version": 1}),
    ("POST", f"/analysis-profiles/{KEY}/active", {"version": 1}),
    ("POST", f"{V1}/deprecate", None),
]


@pytest.mark.parametrize(("method", "path", "body"), WRITES)
def test_a_non_member_changes_nothing(
    client: TestClient, method: str, path: str, body: Any
) -> None:
    created(client)
    before = detail(client)
    response = client.request(method, path, json=body, headers=bearer(MALLORY))
    assert response.status_code == 403, response.text
    assert detail(client) == before
    assert not detail(client, MALLORY)["can_edit"]


def test_a_non_member_creates_nothing(client: TestClient) -> None:
    response = client.post("/analysis-profiles", json=new(), headers=bearer(MALLORY))
    assert response.status_code == 403
    assert client.get(f"/analysis-profiles/{KEY}").status_code == 404


ROUTES = [
    *WRITES,
    ("POST", "/analysis-profiles", new()),
    ("POST", f"{V1}/signatures", None),
    ("GET", f"/analysis-profiles/{KEY}", None),
    ("GET", f"{V1}/validation", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_needs_a_user_token(
    anonymous: TestClient, method: str, path: str, body: Any
) -> None:
    for headers in ({}, {"X-Api-Key": "k"}):
        assert anonymous.request(method, path, json=body, headers=headers).status_code == 401


@pytest.mark.integration
async def test_the_flow_on_postgres(db_engine: AsyncEngine, membership: InMemoryMembership) -> None:
    container = Container(entra_verifier(), PostgresPersistence(db_engine), membership=membership)
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=AUTH) as api:
        await seed_pieces_async(api)
        bad = {**REFERENCES, "prompt_version": 2}
        assert (await api.post("/analysis-profiles", json=new(references=bad))).status_code == 201
        assert (await api.post("/analysis-profiles", json=new())).status_code == 409
        refused = await api.post(f"{V1}/submit")
        assert refused.status_code == 409, refused.text
        assert (await api.get(f"{V1}/validation")).status_code == 404
        assert (await api.patch(V1, json={"references": REFERENCES})).status_code == 200
        submitted = await api.post(f"{V1}/submit")
        assert submitted.json()["digest"] == EXPECTED_DIGEST
        assert (await api.get(f"{V1}/validation")).json() == submitted.json()
        assert (await api.patch(V1, json={"references": bad})).status_code == 409
        active = await api.post(f"/analysis-profiles/{KEY}/active", json={"version": 1})
        assert active.status_code == 200
        found = (await api.get(f"/analysis-profiles/{KEY}")).json()
    assert (found["active_version"], found["can_edit"]) == (1, True)
    assert [(v["version"], v["references"], v["digest"]) for v in found["versions"]] == [
        (1, REFERENCES, EXPECTED_DIGEST)
    ]
