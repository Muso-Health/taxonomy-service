from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from apps.api.app import create_app
from config.container import Container
from taxonomy.infrastructure.acl.entra import EntraTokenVerifier
from tests.support import CLIENT_ID, ISSUER, SCOPE, TENANT, StaticKeySource


def entra_verifier() -> EntraTokenVerifier:
    return EntraTokenVerifier(
        jwks_url="https://unused.example/keys",
        issuer=ISSUER,
        audience=CLIENT_ID,
        tenant_id=TENANT,
        required_scope=SCOPE,
        jwks_client=StaticKeySource(),
    )


@pytest.fixture
def container() -> Container:
    return Container.in_memory(token_verifier=entra_verifier())


@pytest.fixture
def client(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container)) as test_client:
        yield test_client
