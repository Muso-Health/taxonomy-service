"""How a failing membership port surfaces: never as a silent 403."""

from collections.abc import Iterator, Set
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from apps.api.app import create_app
from config.container import Container
from taxonomy.application.errors import MembershipConfigurationError, MembershipUnavailable
from taxonomy.domain.errors import TeamNotInCatalog
from tests.apps.api.conftest import AUTH, TEAM, entra_verifier


class Failing:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        raise self.error


@pytest.fixture
def failing() -> Failing:
    return Failing(MembershipUnavailable("catalog timed out"))


@pytest.fixture
def client_failing(failing: Failing) -> Iterator[TestClient]:
    container = Container.in_memory(token_verifier=entra_verifier(), membership=failing)
    with TestClient(create_app(container), headers=AUTH) as client:
        yield client


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (MembershipUnavailable("catalog timed out"), 503),
        (MembershipConfigurationError("catalog refused the service key (401)"), 502),
        (TeamNotInCatalog(UUID(TEAM)), 409),
    ],
)
def test_membership_failures_are_not_a_forbidden(
    client_failing: TestClient, failing: Failing, error: Exception, status: int
) -> None:
    failing.error = error
    created = client_failing.post(
        "/taxonomies", json={"name": "T", "content_owner_team_id": TEAM}
    ).json()
    tid = created["taxonomy"]["id"]
    response = client_failing.post(f"/taxonomies/{tid}/versions/1/submit")
    assert response.status_code == status, response.text
    assert client_failing.get(f"/taxonomies/{tid}/versions/1").json()["status"] == "draft"
    if status == 502:
        # The cause stays in the logs, not in the answer.
        assert "service key" not in response.text


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (MembershipUnavailable("catalog timed out"), 503),
        (MembershipConfigurationError("catalog refused the service key (401)"), 502),
        (TeamNotInCatalog(UUID(TEAM)), 409),
    ],
)
def test_editing_and_can_edit_fail_like_signing(
    client_failing: TestClient, failing: Failing, error: Exception, status: int
) -> None:
    failing.error = error
    created = client_failing.post(
        "/taxonomies", json={"name": "T", "content_owner_team_id": TEAM}
    ).json()
    tid = created["taxonomy"]["id"]
    before = client_failing.get(f"/taxonomies/{tid}/versions/1").json()
    terms = f"/taxonomies/{tid}/versions/1/terms"
    for response in (
        client_failing.post(terms, json={"code": "A"}),
        client_failing.post(f"/taxonomies/{tid}/drafts", json={"copy_from_version": 1}),
        client_failing.get(f"/taxonomies/{tid}"),
    ):
        assert response.status_code == status, response.text
    assert client_failing.get(f"/taxonomies/{tid}/versions/1").json() == before
