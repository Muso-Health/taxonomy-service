from collections.abc import Set
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.app import create_app
from config.container import Container
from taxonomy.application.errors import MembershipUnavailable
from taxonomy.application.ports.persistence import Repositories
from taxonomy.domain.errors import TeamNotInCatalog
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.apps.api.conftest import AUTH, TEAM, entra_verifier, in_store
from tests.support import OID, bearer

MALLORY = "mallory-oid"
BODY = "malaria: palu; paludisme\nfever: fièvre\n"
OTHER = "  cough : toux ;  quinte\r\n\n"
INVALID_BODIES = [
    "",
    "  \n",
    "malaria",
    ": palu",
    "malaria:",
    "malaria: ;",
    "malaria: palu\nfever",
    "malaria: palu\nmalaria: paludisme",
]
KEY = "entities"
V1 = f"/own-instructions/{KEY}/versions/1"


def new(**overrides: Any) -> dict[str, Any]:
    body = {"key": KEY, "name": "Entities", "content_owner_team_id": TEAM, "body": BODY}
    return {**body, **overrides}


def created(client: TestClient, **overrides: Any) -> dict[str, Any]:
    response = client.post("/own-instructions", json=new(**overrides))
    assert response.status_code == 201, response.text
    found: dict[str, Any] = response.json()
    return found


def detail(client: TestClient, oid: str = OID) -> dict[str, Any]:
    response = client.get(f"/own-instructions/{KEY}", headers=bearer(oid))
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


def validated(client: TestClient, number: int = 1) -> None:
    if number == 1:
        created(client)
    else:
        opened = client.post(f"/own-instructions/{KEY}/drafts", json={"copy_from_version": 1})
        assert opened.status_code == 201, opened.text
    submitted = client.post(f"/own-instructions/{KEY}/versions/{number}/submit")
    assert submitted.json()["status"] == "validated", submitted.text


def activate(client: TestClient, version: int | None) -> Any:
    return client.post(f"/own-instructions/{KEY}/active", json={"version": version})


class CoverageSpy:
    """Records what is asked; answers True."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, UUID, frozenset[str]]] = []

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        self.asked.append((oid, team_id, frozenset(countries)))
        return True


class FailingMembership:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        raise self.error


def test_the_whole_governance_flow(client: TestClient) -> None:
    made = created(client)
    assert (made["own_instructions"]["key"], made["own_instructions"]["active_version_id"]) == (
        KEY,
        None,
    )
    assert "countries" not in made["own_instructions"]
    assert made["own_instructions"]["required_signatures"] == 1
    draft = made["draft"]
    assert (draft["version"], draft["status"], draft["body"]) == (1, "draft", BODY)
    assert (draft["author_oid"], draft["author_display_name"]) == (OID, "Test User")

    edited = client.patch(V1, json={"body": OTHER})
    assert (edited.status_code, edited.json()["body"]) == (200, OTHER)

    submitted = client.post(f"{V1}/submit")
    assert submitted.status_code == 200, submitted.text
    validation = submitted.json()
    assert (validation["own_instructions_key"], validation["version"]) == (KEY, 1)
    assert (validation["status"], validation["stage"]["team_id"]) == ("validated", TEAM)
    assert "countries" not in validation["stage"]
    (signature,) = validation["stage"]["signatures"]
    assert (signature["signer_oid"], signature["signer_display_name"]) == (OID, "Test User")

    assert activate(client, 1).json()["active_version_id"] == draft["id"]
    assert detail(client)["active_version"] == 1
    assert client.post(f"{V1}/deprecate").status_code == 409  # active

    opened = client.post(f"/own-instructions/{KEY}/drafts", json={"label": "two"})
    assert opened.status_code == 201, opened.text
    second = opened.json()
    assert (second["version"], second["label"], second["body"]) == (2, "two", OTHER)
    assert client.post(f"/own-instructions/{KEY}/versions/2/submit").json()["status"] == "validated"
    assert activate(client, 2).status_code == 200
    assert activate(client, 1).status_code == 200  # roll back
    assert detail(client)["active_version"] == 1
    assert activate(client, 2).status_code == 200
    deprecated = client.post(f"{V1}/deprecate")
    assert deprecated.status_code == 200 and deprecated.json()["deprecated_at"] is not None
    assert activate(client, 1).status_code == 409  # deprecated
    assert activate(client, None).json()["active_version_id"] is None
    assert detail(client)["active_version"] is None


# The body


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_an_invalid_body_is_refused(client: TestClient, body: str) -> None:
    assert client.post("/own-instructions", json=new(body=body)).status_code == 422
    assert client.get(f"/own-instructions/{KEY}").status_code == 404
    created(client)
    assert client.patch(V1, json={"body": body}).status_code == 422
    assert detail(client)["versions"][0]["body"] == BODY


def test_the_dictionary_format_is_enforced_line_by_line(client: TestClient) -> None:
    lenient = "a: x;\n\n  b:y ; ; z  \r\ntime: 10:30; noon\n"
    assert created(client, body=lenient)["draft"]["body"] == lenient
    duplicate = client.patch(V1, json={"body": "a: x\nb: y\n a : z"})
    assert duplicate.status_code == 422
    assert "'a'" in duplicate.json()["detail"] and "line 3" in duplicate.json()["detail"]
    malformed = client.patch(V1, json={"body": "a: x\n\nno colon"})
    assert (malformed.status_code, "line 3" in malformed.json()["detail"]) == (422, True)
    assert client.patch(V1, json={"body": "a: x\nb: ;"}).status_code == 422
    assert client.post(f"{V1}/submit").json()["status"] == "validated"
    assert detail(client)["versions"][0]["body"] == lenient


def test_a_draft_without_its_body_is_not_submitted(client: TestClient) -> None:
    body = new()
    del body["body"]
    draft = client.post("/own-instructions", json=body).json()["draft"]
    assert draft["body"] == ""
    assert client.post(f"{V1}/submit").status_code == 422
    assert detail(client)["versions"][0]["status"] == "draft"
    client.patch(V1, json={"body": BODY})
    assert client.post(f"{V1}/submit").json()["status"] == "validated"


def test_a_validated_version_refuses_every_change(client: TestClient) -> None:
    validated(client)
    assert client.patch(V1, json={"body": OTHER}).status_code == 409
    assert client.post(f"{V1}/submit").status_code == 409
    assert client.post(f"{V1}/signatures").status_code == 409
    version = detail(client)["versions"][0]
    assert (version["status"], version["body"]) == ("validated", BODY)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/own-instructions", new(countries=["ML"])),
        ("POST", "/own-instructions", new(required_signatures=2)),
        ("POST", "/own-instructions", new(key="Not A Slug")),
        ("POST", "/own-instructions", new(name=" ")),
        ("PATCH", V1, {"body": BODY, "status": "validated"}),
        ("PATCH", V1, {"body": None}),
        ("PATCH", V1, {}),
        ("POST", f"/own-instructions/{KEY}/drafts", {"terms": []}),
        ("POST", f"/own-instructions/{KEY}/active", {"version": 1, "x": 1}),
    ],
)
def test_a_malformed_request_is_422(
    client: TestClient, method: str, path: str, body: dict[str, Any]
) -> None:
    if path != "/own-instructions":
        created(client)
    assert client.request(method, path, json=body).status_code == 422


# Drafts and lookups


def test_the_key_is_unique(client: TestClient) -> None:
    created(client)
    assert client.post("/own-instructions", json=new()).status_code == 409


def test_a_second_open_version_is_refused_naming_the_first(client: TestClient) -> None:
    created(client)
    response = client.post(f"/own-instructions/{KEY}/drafts", json={})
    assert response.status_code == 409
    assert response.json()["open_version"] == {"version": 1, "status": "draft"}


def test_a_draft_copies_the_active_version_or_a_named_one(client: TestClient) -> None:
    validated(client)
    assert client.post(f"/own-instructions/{KEY}/drafts", json={}).status_code == 404  # none active
    missing = client.post(f"/own-instructions/{KEY}/drafts", json={"copy_from_version": 9})
    assert missing.status_code == 404
    named = client.post(f"/own-instructions/{KEY}/drafts", json={"copy_from_version": 1})
    assert (named.status_code, named.json()["body"]) == (201, BODY)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "", None),
        ("POST", "/drafts", {}),
        ("POST", "/active", {"version": None}),
        ("PATCH", "/versions/1", {"body": BODY}),
        ("POST", "/versions/1/submit", None),
        ("POST", "/versions/1/signatures", None),
        ("POST", "/versions/1/deprecate", None),
        ("GET", "/versions/1/validation", None),
    ],
)
def test_unknown_own_instructions_or_version_is_404(
    client: TestClient, method: str, path: str, body: Any
) -> None:
    assert client.request(method, f"/own-instructions/other{path}", json=body).status_code == 404
    if "versions" in path:
        created(client)
        missing = f"/own-instructions/{KEY}{path.replace('/1', '/9')}"
        assert client.request(method, missing, json=body).status_code == 404


def test_only_a_validated_version_is_activated_or_deprecated(client: TestClient) -> None:
    created(client)
    assert activate(client, 1).status_code == 409
    assert client.post(f"{V1}/deprecate").status_code == 409


# Who


def test_the_detail_says_whether_the_caller_may_edit(client: TestClient) -> None:
    created(client)
    mine, theirs = detail(client), detail(client, MALLORY)
    assert (mine["can_edit"], theirs["can_edit"]) == (True, False)
    assert mine["versions"] == theirs["versions"]
    assert [(v["version"], v["body"]) for v in mine["versions"]] == [(1, BODY)]


WRITES: list[tuple[str, str, Any]] = [
    ("POST", "/own-instructions", new(key="another")),
    ("POST", f"/own-instructions/{KEY}/drafts", {"copy_from_version": 1}),
    ("PATCH", V1, {"body": OTHER}),
    ("POST", f"{V1}/submit", None),
    ("POST", f"/own-instructions/{KEY}/active", {"version": None}),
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
    assert "countries" not in response.json()["detail"]
    assert detail(client) == before
    assert client.get("/own-instructions/another").status_code == 404


def test_a_member_for_some_countries_only_does_not_cover_global_own_instructions(
    client: TestClient, membership: InMemoryMembership
) -> None:
    created(client)
    membership.grant(MALLORY, UUID(TEAM), ["ML"])
    response = client.patch(V1, json={"body": OTHER}, headers=bearer(MALLORY))
    assert response.status_code == 403


def test_a_waiting_version_is_signed_by_a_member_once(
    client: TestClient, container: Container, membership: InMemoryMembership
) -> None:
    created(client)

    async def two_signatures(repos: Repositories) -> None:
        from uuid import uuid4

        aggregate = await repos.own_instructions.get(KEY)
        assert aggregate is not None
        version = await repos.own_instructions_versions.get(aggregate.id, 1)
        assert version is not None
        aggregate.required_signatures = 2
        version.submit(
            stage_id=uuid4(),
            own_instructions=aggregate,
            now=container.clock.now(),
            author_covers=True,
        )
        await repos.own_instructions_versions.save(version)

    in_store(client, container, two_signatures)
    again = client.post(f"{V1}/signatures")
    assert again.status_code == 409 and "already signed" in again.json()["detail"]
    refused = client.post(f"{V1}/signatures", headers=bearer(MALLORY))
    assert refused.status_code == 403 and "countries" not in refused.json()["detail"]
    assert client.patch(V1, json={"body": OTHER}).status_code == 409
    membership.grant(MALLORY, UUID(TEAM))
    signed = client.post(f"{V1}/signatures", headers=bearer(MALLORY))
    assert signed.json()["status"] == "validated", signed.text
    assert [s["signer_oid"] for s in signed.json()["stage"]["signatures"]] == [OID, MALLORY]


def test_an_author_who_no_longer_covers_does_not_sign_at_submit(
    client: TestClient, membership: InMemoryMembership
) -> None:
    created(client)
    membership.revoke(OID, UUID(TEAM))
    membership.grant(MALLORY, UUID(TEAM))
    submitted = client.post(f"{V1}/submit", headers=bearer(MALLORY)).json()
    assert (submitted["status"], submitted["stage"]["signatures"]) == ("in_validation", [])
    signed = client.post(f"{V1}/signatures", headers=bearer(MALLORY)).json()
    assert signed["status"] == "validated"


def test_coverage_is_always_asked_for_every_country() -> None:
    spy = CoverageSpy()
    container = Container.in_memory(token_verifier=entra_verifier(), membership=spy)
    with TestClient(create_app(container), headers=AUTH) as client:
        validated(client)
        detail(client)
        activate(client, 1)
    assert spy.asked and set(spy.asked) == {(OID, UUID(TEAM), frozenset[str]())}


@pytest.mark.parametrize(
    ("error", "status"), [(MembershipUnavailable("down"), 503), (TeamNotInCatalog(TEAM), 409)]
)
def test_a_membership_failure_is_never_a_refusal(error: Exception, status: int) -> None:
    container = Container.in_memory(
        token_verifier=entra_verifier(), membership=FailingMembership(error)
    )
    with TestClient(create_app(container), headers=AUTH) as client:
        assert client.post("/own-instructions", json=new()).status_code == status


def test_an_owner_changed_while_membership_is_asked_is_a_conflict() -> None:
    class MovesTheOwner(CoverageSpy):
        async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
            async with container.persistence.writing() as repos:
                aggregate = await repos.own_instructions.get(KEY)
                if aggregate is not None:
                    aggregate.content_owner_team_id = UUID(int=team_id.int + 1)
                    await repos.own_instructions.save(aggregate)
            return True

    container = Container.in_memory(token_verifier=entra_verifier(), membership=MovesTheOwner())
    with TestClient(create_app(container), headers=AUTH) as client:
        created(client)
        for method, path, body in WRITES[1:]:
            response = client.request(method, path, json=body)
            assert response.status_code == 409, path
            assert "changed while membership" in response.json()["detail"], path


ROUTES = [
    *WRITES,
    ("POST", f"{V1}/signatures", None),
    ("GET", f"/own-instructions/{KEY}", None),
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
        assert (await api.post("/own-instructions", json=new())).status_code == 201
        assert (await api.post("/own-instructions", json=new())).status_code == 409
        assert (await api.patch(V1, json={"body": OTHER})).status_code == 200
        assert (await api.get(f"{V1}/validation")).status_code == 404
        submitted = await api.post(f"{V1}/submit")
        assert submitted.json()["status"] == "validated"
        assert (await api.get(f"{V1}/validation")).json() == submitted.json()
        assert (await api.patch(V1, json={"body": BODY})).status_code == 409
        active = await api.post(f"/own-instructions/{KEY}/active", json={"version": 1})
        assert active.status_code == 200
        assert (await api.post(f"/own-instructions/{KEY}/drafts", json={})).json()["body"] == OTHER
        second = await api.post(f"/own-instructions/{KEY}/versions/2/submit")
        assert second.status_code == 200
        await api.post(f"/own-instructions/{KEY}/active", json={"version": 2})
        assert (await api.post(f"{V1}/deprecate")).status_code == 200
        found = (await api.get(f"/own-instructions/{KEY}")).json()
        stored = (await api.get(f"/own-instructions/{KEY}/versions/2/validation")).json()
    assert stored == second.json()
    assert (found["active_version"], found["can_edit"]) == (2, True)
    assert [(v["version"], v["body"]) for v in found["versions"]] == [(1, OTHER), (2, OTHER)]
