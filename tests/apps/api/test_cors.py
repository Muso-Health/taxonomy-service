"""CORS for the catalog's browser front, which calls the Entra-authenticated routes from its
own origin with a Bearer token: an allow-list of origins, no credentials (cookies)."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from apps.api.app import create_app
from config.container import Container
from tests.apps.api.conftest import AUTH, entra_verifier

FRONT = "https://data-catalog.test.musohealth.app"
OTHER = "https://evil.example"


@contextmanager
def _client(origins: tuple[str, ...]) -> Iterator[TestClient]:
    container = Container.in_memory(token_verifier=entra_verifier())
    with TestClient(create_app(container, cors_allowed_origins=origins)) as client:
        yield client


@pytest.fixture
def browser() -> Iterator[TestClient]:
    with _client((FRONT, "http://localhost:5173")) as client:
        yield client


def _preflight(
    client: TestClient, origin: str, method: str, headers: str = "authorization,content-type"
) -> dict[str, str]:
    response = client.options(
        "/taxonomies/00000000-0000-4000-8000-000000000000/versions/1/terms/x",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": headers,
        },
    )
    return {"status": str(response.status_code), **response.headers}


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH", "DELETE"])
def test_the_front_origin_may_send_every_method_the_api_uses(
    browser: TestClient, method: str
) -> None:
    answer = _preflight(browser, FRONT, method)
    assert answer["status"] == "200"
    assert answer["access-control-allow-origin"] == FRONT
    assert method in answer["access-control-allow-methods"]
    allowed = answer["access-control-allow-headers"].lower()
    assert "authorization" in allowed and "content-type" in allowed
    assert "access-control-allow-credentials" not in answer


def test_an_actual_read_from_the_front_carries_its_origin(browser: TestClient) -> None:
    response = browser.get("/taxonomies", headers={**AUTH, "Origin": FRONT})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == FRONT
    assert "access-control-allow-credentials" not in response.headers
    assert "origin" in response.headers.get("vary", "").lower()


def test_an_origin_not_listed_gets_no_cors_answer(browser: TestClient) -> None:
    answer = _preflight(browser, OTHER, "POST")
    assert answer["status"] == "400"
    assert "access-control-allow-origin" not in answer
    response = browser.get("/taxonomies", headers={**AUTH, "Origin": OTHER})
    assert "access-control-allow-origin" not in response.headers


def test_methods_and_headers_beyond_the_api_are_refused(browser: TestClient) -> None:
    assert _preflight(browser, FRONT, "PUT")["status"] == "400"
    # The /service read key is for backends: a browser may not send it.
    assert _preflight(browser, FRONT, "GET", "x-api-key")["status"] == "400"


def test_no_origin_configured_means_no_cors_at_all() -> None:
    with _client(()) as client:
        answer = _preflight(client, FRONT, "POST")
    assert answer["status"] == "405"
    assert "access-control-allow-origin" not in answer
