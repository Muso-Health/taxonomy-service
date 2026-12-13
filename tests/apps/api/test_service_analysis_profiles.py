"""The machine-to-machine read of analysis profiles (/service/analysis-profiles), by stable
key, with the X-Api-Key read key: a validated version with its digest and its three pieces
resolved in one answer; a deprecated version is still served by number; a draft or a
version in validation is not found."""

from collections.abc import Iterator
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
    OWN_BODY,
    PROMPT_BODY,
    REFERENCES,
    seed_pieces,
    seed_pieces_async,
)
from tests.support import OID, bearer

READ_KEY = "read-key-for-tests"
KEY = {"X-Api-Key": READ_KEY}
PROFILE = "/analysis-profiles/default"
ACTIVE = "/service/analysis-profiles/default/active"
VERSIONS = "/service/analysis-profiles/default/versions"
NEW = {"key": "default", "name": "Default", "content_owner_team_id": TEAM, "references": REFERENCES}

EXPECTED: dict[str, Any] = {
    "key": "default",
    "status": "validated",
    "digest": EXPECTED_DIGEST,
    "taxonomy": {
        "slug": "community-feedback",
        "version": 1,
        "terms": [
            {
                "code": "health",
                "position": 0,
                "fields": [{"key": "label", "lang": "fr", "value": "Santé"}],
                "children": [{"code": "fever", "position": 0, "fields": [], "children": []}],
            },
            {"code": "safety", "position": 1, "fields": [], "children": []},
        ],
    },
    "prompt": {"key": "classify", "version": 1, "body": PROMPT_BODY},
    "own_instructions": {"key": "entities", "version": 1, "body": OWN_BODY},
}


@pytest.fixture
def container(membership: InMemoryMembership) -> Container:
    return Container.in_memory(
        token_verifier=entra_verifier(), membership=membership, service_read_key=READ_KEY
    )


@pytest.fixture
def user(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container), headers=AUTH) as test_client:
        yield test_client


@pytest.fixture
def service(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container)) as test_client:
        yield test_client


def ok(response: Any) -> Any:
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture
def two_versions(user: TestClient) -> TestClient:
    """Versions 1 and 2 validated (the same content), 2 active, 1 deprecated, 3 a draft."""
    seed_pieces(user)
    ok(user.post("/analysis-profiles", json=NEW))
    ok(user.post(f"{PROFILE}/versions/1/submit"))
    ok(user.post(f"{PROFILE}/drafts", json={"copy_from_version": 1}))
    ok(user.post(f"{PROFILE}/versions/2/submit"))
    ok(user.post(f"{PROFILE}/active", json={"version": 2}))
    ok(user.post(f"{PROFILE}/versions/1/deprecate"))
    ok(user.post(f"{PROFILE}/drafts", json={"copy_from_version": 2}))
    return user


def test_the_active_version_is_served_with_its_pieces_resolved(
    two_versions: TestClient, service: TestClient
) -> None:
    response = service.get(ACTIVE, headers=KEY)
    assert response.status_code == 200, response.text
    assert response.json() == {**EXPECTED, "version": 2}


def test_a_validated_version_is_served_by_number_even_deprecated(
    two_versions: TestClient, service: TestClient
) -> None:
    response = service.get(f"{VERSIONS}/1", headers=KEY)
    assert response.status_code == 200, response.text
    assert response.json() == {**EXPECTED, "version": 1}


def test_a_draft_or_a_version_in_validation_is_not_found(
    two_versions: TestClient, service: TestClient, membership: InMemoryMembership
) -> None:
    assert service.get(f"{VERSIONS}/3", headers=KEY).status_code == 404  # a draft
    membership.revoke(OID, UUID(TEAM))
    membership.grant("signer", UUID(TEAM))
    pending = two_versions.post(f"{PROFILE}/versions/3/submit", headers=bearer("signer"))
    assert pending.json()["status"] == "in_validation"
    hidden = service.get(f"{VERSIONS}/3", headers=KEY)
    missing = service.get(f"{VERSIONS}/9", headers=KEY)
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == {"detail": "analysis profile 'default' has no version 3"}


def test_what_does_not_exist_is_404(user: TestClient, service: TestClient) -> None:
    assert service.get(ACTIVE, headers=KEY).status_code == 404
    seed_pieces(user)
    ok(user.post("/analysis-profiles", json=NEW))
    ok(user.post(f"{PROFILE}/versions/1/submit"))
    assert service.get(ACTIVE, headers=KEY).status_code == 404  # validated, none active
    assert service.get(f"{VERSIONS}/1", headers=KEY).status_code == 200


@pytest.mark.parametrize("headers", [{}, {"X-Api-Key": "wrong"}, AUTH])
def test_without_the_right_key_it_is_401(
    two_versions: TestClient, service: TestClient, headers: dict[str, str]
) -> None:
    for path in (ACTIVE, f"{VERSIONS}/2", "/service/analysis-profiles/nothing/active"):
        response = service.get(path, headers=headers)
        assert response.status_code == 401, path
        assert READ_KEY not in response.text


def test_the_read_key_opens_no_management_route(
    two_versions: TestClient, service: TestClient
) -> None:
    assert service.get(PROFILE, headers=KEY).status_code == 401


@pytest.mark.integration
async def test_the_service_read_on_postgres(
    db_engine: AsyncEngine, membership: InMemoryMembership
) -> None:
    container = Container(
        entra_verifier(),
        PostgresPersistence(db_engine),
        membership=membership,
        service_read_key=READ_KEY,
    )
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=AUTH) as api:
        await seed_pieces_async(api)
        assert (await api.post("/analysis-profiles", json=NEW)).status_code == 201
        assert (await api.get(f"{VERSIONS}/1", headers=KEY)).status_code == 404
        assert (await api.post(f"{PROFILE}/versions/1/submit")).status_code == 200
        assert (await api.post(f"{PROFILE}/active", json={"version": 1})).status_code == 200
        active = await api.get(ACTIVE, headers=KEY)
    assert active.status_code == 200, active.text
    assert active.json() == {**EXPECTED, "version": 1}
