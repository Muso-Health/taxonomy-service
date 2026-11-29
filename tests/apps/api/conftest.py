from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app import create_app
from config.container import Container
from taxonomy.application.ports.persistence import Repositories
from taxonomy.infrastructure.acl.entra import EntraTokenVerifier
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.support import (
    CLIENT_ID,
    ISSUER,
    OID,
    SCOPE,
    TENANT,
    StaticKeySource,
    sign,
    valid_claims,
)

TEAM = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def entra_verifier() -> EntraTokenVerifier:
    return EntraTokenVerifier(
        jwks_url="https://unused.example/keys",
        issuer=ISSUER,
        audience=CLIENT_ID,
        tenant_id=TENANT,
        required_scope=SCOPE,
        jwks_client=StaticKeySource(),
    )


AUTH = {"Authorization": f"Bearer {sign(valid_claims(exp=4_102_444_800))}"}


@pytest.fixture
def membership() -> InMemoryMembership:
    """The default caller (OID) is a member of TEAM, the content owner of what `create`
    makes, so it may edit drafts; revoke it to act as an outsider."""
    membership = InMemoryMembership()
    membership.grant(OID, UUID(TEAM))
    return membership


@pytest.fixture
def container(membership: InMemoryMembership) -> Container:
    return Container.in_memory(token_verifier=entra_verifier(), membership=membership)


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container), headers=AUTH) as test_client:
        yield test_client


@pytest.fixture
def anonymous(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container)) as test_client:
        yield test_client


def in_store(
    client: TestClient, container: Container, change: Callable[[Repositories], Awaitable[Any]]
) -> Any:
    """Changes the store directly (what governance will do later), on the app's loop."""

    async def run() -> Any:
        async with container.persistence.writing() as repos:
            return await change(repos)

    assert client.portal is not None
    return client.portal.call(run)


def create(client: TestClient, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "slug": "icd-10",
        "name": "ICD-10",
        "description": "Diagnoses",
        "countries": ["ML"],
        "content_owner_team_id": TEAM,
    }
    body.update(overrides)
    response = client.post("/taxonomies", json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def add_term(client: TestClient, taxonomy_id: str, version: int = 1, **body: Any) -> UUID:
    response = client.post(f"/taxonomies/{taxonomy_id}/versions/{version}/terms", json=body)
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


def through_validation(
    client: TestClient, container: Container, taxonomy_id: str, number: int, *, complete: bool
) -> None:
    """Submits the version and, when `complete`, signs it to validated, through the domain
    (as the governance use cases do)."""

    async def run(repos: Repositories) -> None:
        taxonomy = await repos.taxonomies.get(UUID(taxonomy_id))
        version = await repos.versions.get(UUID(taxonomy_id), number)
        assert taxonomy is not None and version is not None
        taxonomy.required_signatures = 1 if complete else 2
        version.submit(stage_id=uuid4(), taxonomy=taxonomy, now=NOW, author_covers=complete)
        await repos.versions.save(version)

    in_store(client, container, run)
