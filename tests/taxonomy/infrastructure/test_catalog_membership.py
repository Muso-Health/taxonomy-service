"""The catalog coverage adapter against a mocked catalog (httpx.MockTransport)."""

from collections.abc import Callable
from uuid import UUID

import httpx
import pytest

from taxonomy.application.errors import MembershipConfigurationError, MembershipUnavailable
from taxonomy.domain.errors import TeamNotInCatalog
from taxonomy.infrastructure.acl.catalog_membership import CatalogMembership

TEAM = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
KEY = "svc-key-123"


def membership(handler: Callable[[httpx.Request], httpx.Response]) -> CatalogMembership:
    return CatalogMembership(
        base_url="https://catalog.example/api/",
        service_key=KEY,
        timeout_seconds=2,
        transport=httpx.MockTransport(handler),
    )


def answering(status: int, body: object = None) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    return handler


@pytest.mark.parametrize("covers", [True, False])
async def test_covers_is_the_catalogs_answer(covers: bool) -> None:
    adapter = membership(answering(200, {"covers": covers, "registered": True}))
    assert await adapter.covers("oid-1", TEAM, frozenset({"ML"})) is covers


async def test_the_request_names_the_team_the_oid_each_country_and_the_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"covers": True, "registered": True})

    await membership(handler).covers("oid-1", TEAM, frozenset({"ML", "CI"}))
    [request] = seen
    assert request.method == "GET"
    assert request.url.scheme == "https"
    assert request.url.host == "catalog.example"
    assert request.url.path == f"/api/service/teams/{TEAM}/coverage"
    assert request.url.params.get_list("oid") == ["oid-1"]
    assert request.url.params.get_list("country") == ["CI", "ML"]  # alpha-2, as is
    assert request.headers["X-API-Key"] == KEY


async def test_an_every_country_taxonomy_sends_no_country() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"covers": False, "registered": False})

    assert not await membership(handler).covers("oid-1", TEAM, frozenset())
    assert seen[0].url.params.get_list("country") == []


async def test_an_unknown_team_is_a_team_not_found_error() -> None:
    adapter = membership(answering(404, {"detail": "Unknown team"}))
    with pytest.raises(TeamNotInCatalog, match=str(TEAM)):
        await adapter.covers("oid-1", TEAM, frozenset({"ML"}))


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refused_key_is_a_configuration_error(status: int) -> None:
    with pytest.raises(MembershipConfigurationError):
        await membership(answering(status, {"detail": "no"})).covers("o", TEAM, frozenset())


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (422, {"detail": "bad oid"}),
        (400, None),
        (302, None),
        (200, {"registered": True}),
        (200, {"covers": "yes"}),
        (200, ["covers"]),
    ],
)
async def test_an_unexpected_answer_is_a_configuration_error(status: int, body: object) -> None:
    with pytest.raises(MembershipConfigurationError):
        await membership(answering(status, body)).covers("o", TEAM, frozenset({"ML"}))


async def test_a_non_json_answer_is_a_configuration_error() -> None:
    adapter = membership(lambda request: httpx.Response(200, text="<html>"))
    with pytest.raises(MembershipConfigurationError):
        await adapter.covers("o", TEAM, frozenset({"ML"}))


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
async def test_a_server_error_is_transient(status: int) -> None:
    with pytest.raises(MembershipUnavailable):
        await membership(answering(status, {"detail": "down"})).covers("o", TEAM, frozenset())


@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout("slow"),
        httpx.ConnectTimeout("slow"),
        httpx.ConnectError("refused"),
    ],
)
async def test_a_timeout_or_network_failure_is_transient(error: Exception) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    with pytest.raises(MembershipUnavailable):
        await membership(handler).covers("o", TEAM, frozenset({"ML"}))


async def test_the_key_never_appears_in_errors() -> None:
    for status in (401, 404, 422, 500):
        with pytest.raises(Exception) as caught:
            await membership(answering(status, {"detail": KEY})).covers("o", TEAM, frozenset())
        assert KEY not in str(caught.value)


async def test_the_timeout_is_applied_and_redirects_are_not_followed() -> None:
    adapter = membership(answering(200, {"covers": True, "registered": True}))
    assert adapter.timeout_seconds == 2
    assert not adapter.follows_redirects
    await adapter.aclose()
