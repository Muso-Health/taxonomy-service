"""The machine-to-machine read of own instructions (/service/own-instructions), by stable
key: validated versions only, with the X-Api-Key read key."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.app import create_app
from config.container import Container
from taxonomy.application.ports.persistence import Repositories
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.apps.api.conftest import AUTH, NOW, entra_verifier, in_store
from tests.taxonomy.domain.own_instructions_builders import (
    an_own_instructions_version,
    own_instructions,
)

READ_KEY = "read-key-for-tests"
KEY = {"X-Api-Key": READ_KEY}
ACTIVE = "/service/own-instructions/entities/active"
VERSIONS = "/service/own-instructions/entities/versions"
BODIES = {n: f"  Body {n}: term ; other\r\n\nlabel: x\n" for n in (1, 2, 3)}


@pytest.fixture
def container(membership: InMemoryMembership) -> Container:
    return Container.in_memory(
        token_verifier=entra_verifier(), membership=membership, service_read_key=READ_KEY
    )


@pytest.fixture
def service(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container)) as test_client:
        yield test_client


async def store(
    repos: Repositories,
    *,
    active: int | None = 2,
    last: VersionStatus = VersionStatus.DRAFT,
    deprecated: bool = False,
) -> None:
    """Versions 1 and 2 validated (1 possibly deprecated), version 3 `last`."""
    aggregate = own_instructions()
    await repos.own_instructions.add(aggregate)
    for number, status in ((1, VersionStatus.VALIDATED), (2, VersionStatus.VALIDATED), (3, last)):
        version = an_own_instructions_version(
            aggregate.id, version=number, status=status, body=BODIES[number]
        )
        if number == 1 and deprecated:
            version.deprecate(now=NOW, active_version_id=None)
        await repos.own_instructions_versions.add(version)
        if number == active:
            aggregate.set_active(version, now=NOW)
    await repos.own_instructions.save(aggregate)


def answer(number: int) -> dict[str, object]:
    return {
        "key": "entities",
        "version": number,
        "status": "validated",
        "body": BODIES[number],
    }


@pytest.mark.parametrize("active", [1, 2])
def test_the_active_version_is_read_by_key(
    service: TestClient, container: Container, active: int
) -> None:
    in_store(service, container, lambda repos: store(repos, active=active))
    response = service.get(ACTIVE, headers=KEY)
    assert response.status_code == 200, response.text
    assert response.json() == answer(active)


def test_a_validated_version_is_read_by_number_whatever_is_active(
    service: TestClient, container: Container
) -> None:
    in_store(service, container, store)
    for number in (1, 2):
        response = service.get(f"{VERSIONS}/{number}", headers=KEY)
        assert response.status_code == 200, response.text
        assert response.json() == answer(number)


def test_a_deprecated_version_is_served_without_a_marker(
    service: TestClient, container: Container
) -> None:
    in_store(service, container, lambda repos: store(repos, deprecated=True))
    response = service.get(f"{VERSIONS}/1", headers=KEY)
    assert (response.status_code, response.json()) == (200, answer(1))


@pytest.mark.parametrize("last", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_a_version_not_validated_is_404_like_a_missing_one(
    service: TestClient, container: Container, last: VersionStatus
) -> None:
    in_store(service, container, lambda repos: store(repos, last=last))
    hidden = service.get(f"{VERSIONS}/3", headers=KEY)
    missing = service.get(f"{VERSIONS}/4", headers=KEY)
    assert (hidden.status_code, missing.status_code) == (404, 404)
    assert hidden.json()["detail"].replace("3", "4") == missing.json()["detail"]


def test_what_does_not_exist_is_404(service: TestClient, container: Container) -> None:
    in_store(service, container, lambda repos: store(repos, active=None))
    for path in (
        ACTIVE,  # none active
        "/service/own-instructions/other/active",
        "/service/own-instructions/other/versions/1",
        f"/service/own-instructions/{uuid4()}/active",
    ):
        assert service.get(path, headers=KEY).status_code == 404, path


def test_own_instructions_are_not_read_by_their_id(
    service: TestClient, container: Container
) -> None:
    found: list[UUID] = []

    async def stored(repos: Repositories) -> None:
        await store(repos)
        aggregate = await repos.own_instructions.get("entities")
        assert aggregate is not None
        found.append(aggregate.id)

    in_store(service, container, stored)
    assert (
        service.get(f"/service/own-instructions/{found[0]}/active", headers=KEY).status_code == 404
    )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Api-Key": ""},
        {"X-Api-Key": "wrong"},
        {"X-Api-Key": READ_KEY + "x"},
        AUTH,  # an Entra user token is not a service key
    ],
)
def test_without_the_right_key_it_is_401(
    service: TestClient, container: Container, headers: dict[str, str]
) -> None:
    in_store(service, container, store)
    for path in (
        ACTIVE,
        f"{VERSIONS}/1",
        "/service/own-instructions/other/active",  # 401 before 404: nothing is disclosed
        f"{VERSIONS}/9",
    ):
        response = service.get(path, headers=headers)
        assert response.status_code == 401, path
        assert response.headers["WWW-Authenticate"] == "ApiKey"
        assert READ_KEY not in response.text and "Body" not in response.text


def test_without_a_configured_key_every_read_is_401() -> None:
    container = Container.in_memory(token_verifier=entra_verifier())
    with TestClient(create_app(container)) as service:
        for headers in ({}, {"X-Api-Key": ""}, {"X-Api-Key": "anything"}):
            assert service.get(ACTIVE, headers=headers).status_code == 401


@pytest.mark.integration
async def test_the_reads_on_postgres(db_engine: AsyncEngine) -> None:
    persistence = PostgresPersistence(db_engine)
    async with persistence.writing() as repos:
        await store(repos, deprecated=True)
    container = Container(entra_verifier(), persistence, service_read_key=READ_KEY)
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=KEY) as api:
        assert (await api.get(ACTIVE)).json() == answer(2)
        assert (await api.get(f"{VERSIONS}/1")).json() == answer(1)
        assert (await api.get(f"{VERSIONS}/3")).status_code == 404
