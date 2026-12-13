"""The machine-to-machine read (/service, for backend consumers): an X-Api-Key checked
against the configured read key, never an Entra token; the resolved version with its
nested term tree."""

from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app import create_app
from config.container import Container
from taxonomy.application.ports.persistence import Repositories
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from tests.apps.api.conftest import (
    AUTH,
    NOW,
    add_term,
    create,
    entra_verifier,
    in_store,
    through_validation,
)

READ_KEY = "read-key-for-tests"
KEY = {"X-Api-Key": READ_KEY}
MISSING = "00000000-0000-4000-8000-000000000000"


@pytest.fixture
def container(membership: InMemoryMembership) -> Container:
    return Container.in_memory(
        token_verifier=entra_verifier(), membership=membership, service_read_key=READ_KEY
    )


@pytest.fixture
def service(container: Container) -> Iterator[TestClient]:
    with TestClient(create_app(container)) as test_client:
        yield test_client


def _seeded(service: TestClient, container: Container, *, active: bool = True) -> Taxonomy:
    taxonomy = Taxonomy.create(
        id=uuid4(),
        slug="community-feedback-categories",
        name="Community feedback categories",
        description="Feedback",
        countries=frozenset({"ML", "CI"}),
        content_owner_team_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        now=NOW,
    )
    group = uuid4()
    terms = (
        Term(
            id=group,
            parent_id=None,
            code="other",
            position=0,
            fields=(
                Field(key="label", lang="fr", value="Autre"),
                Field(key="description", lang="en", value="Anything else"),
            ),
        ),
        Term(
            id=uuid4(),
            parent_id=group,
            code="other",
            position=0,
            fields=(
                Field(key="label", lang="fr", value="Autre"),
                Field(key="definition", lang="en", value="Not elsewhere"),
                Field(key="provenance_tag", lang=None, value="FocusGroup"),
            ),
        ),
        Term(id=uuid4(), parent_id=None, code="safety", position=1, fields=()),
    )
    version = TaxonomyVersion.seeded(id=uuid4(), taxonomy_id=taxonomy.id, now=NOW, terms=terms)

    async def store(repos: Repositories) -> None:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(version)
        if active:
            taxonomy.set_active(version, now=NOW)
            await repos.taxonomies.save(taxonomy)

    in_store(service, container, store)
    return taxonomy


EXPECTED_TERMS: list[dict[str, Any]] = [
    {
        "code": "other",
        "position": 0,
        "fields": [
            {"key": "label", "lang": "fr", "value": "Autre"},
            {"key": "description", "lang": "en", "value": "Anything else"},
        ],
        "children": [
            {
                "code": "other",
                "position": 0,
                "fields": [
                    {"key": "label", "lang": "fr", "value": "Autre"},
                    {"key": "definition", "lang": "en", "value": "Not elsewhere"},
                    {"key": "provenance_tag", "lang": None, "value": "FocusGroup"},
                ],
                "children": [],
            }
        ],
    },
    {"code": "safety", "position": 1, "fields": [], "children": []},
]


def test_the_active_version_is_resolved_with_its_nested_tree(
    service: TestClient, container: Container
) -> None:
    taxonomy = _seeded(service, container)
    response = service.get(f"/service/taxonomies/{taxonomy.id}/active", headers=KEY)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "taxonomy_id": str(taxonomy.id),
        "slug": "community-feedback-categories",
        "name": "Community feedback categories",
        "countries": ["CI", "ML"],
        "version": 1,
        "status": "validated",
        "terms": EXPECTED_TERMS,
    }


def test_a_validated_version_is_read_by_number_with_its_tree(
    service: TestClient, container: Container
) -> None:
    taxonomy = _seeded(service, container, active=False)  # validated, not even active
    response = service.get(f"/service/taxonomies/{taxonomy.id}/versions/1", headers=KEY)
    assert response.status_code == 200
    body = response.json()
    assert (body["version"], body["status"]) == (1, "validated")
    assert body["terms"] == EXPECTED_TERMS


def test_a_version_not_validated_is_404_like_a_missing_one(
    service: TestClient, container: Container
) -> None:
    with TestClient(create_app(container), headers=AUTH) as user:
        draft_id = create(user, slug="drafted")["taxonomy"]["id"]
        add_term(user, draft_id, code="A")
        pending_id = create(user, slug="pending")["taxonomy"]["id"]
        through_validation(user, container, pending_id, 1, complete=False)
        # Still visible to users with a token.
        assert user.get(f"/taxonomies/{draft_id}/versions/1").status_code == 200
    for taxonomy_id in (draft_id, pending_id):
        hidden = service.get(f"/service/taxonomies/{taxonomy_id}/versions/1", headers=KEY)
        missing = service.get(f"/service/taxonomies/{taxonomy_id}/versions/9", headers=KEY)
        assert hidden.status_code == missing.status_code == 404
        assert missing.json() == {"detail": f"taxonomy {taxonomy_id} has no version 9"}
        assert hidden.json() == {"detail": f"taxonomy {taxonomy_id} has no version 1"}
        assert "draft" not in hidden.text and "validation" not in hidden.text


def test_what_does_not_exist_is_404(service: TestClient, container: Container) -> None:
    inactive = _seeded(service, container, active=False)
    for path in (
        f"/service/taxonomies/{MISSING}/active",
        f"/service/taxonomies/{MISSING}/versions/1",
        f"/service/taxonomies/{inactive.id}/versions/2",
        f"/service/taxonomies/{inactive.id}/active",
    ):
        assert service.get(path, headers=KEY).status_code == 404, path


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
    taxonomy = _seeded(service, container)
    for path in (
        f"/service/taxonomies/{taxonomy.id}/active",
        f"/service/taxonomies/{taxonomy.id}/versions/1",
        f"/service/taxonomies/{MISSING}/active",  # 401 before 404: nothing is disclosed
    ):
        response = service.get(path, headers=headers)
        assert response.status_code == 401, path
        assert response.headers["WWW-Authenticate"] == "ApiKey"
        assert READ_KEY not in response.text


def test_the_header_name_is_case_insensitive(service: TestClient, container: Container) -> None:
    taxonomy = _seeded(service, container)
    response = service.get(
        f"/service/taxonomies/{taxonomy.id}/active", headers={"x-api-key": READ_KEY}
    )
    assert response.status_code == 200


def test_the_read_key_opens_no_user_route(service: TestClient, container: Container) -> None:
    taxonomy = _seeded(service, container)
    assert service.get("/taxonomies", headers=KEY).status_code == 401
    assert service.get(f"/taxonomies/{taxonomy.id}/active", headers=KEY).status_code == 401


def test_without_a_configured_key_every_service_read_is_401() -> None:
    container = Container.in_memory(token_verifier=entra_verifier())
    with TestClient(create_app(container)) as service:
        for headers in ({}, {"X-Api-Key": ""}, {"X-Api-Key": "anything"}):
            response = service.get(f"/service/taxonomies/{MISSING}/active", headers=headers)
            assert response.status_code == 401


# By slug: the taxonomy's stable handle across environments.

SLUG = "community-feedback-categories"


def test_the_active_version_is_resolved_by_slug(service: TestClient, container: Container) -> None:
    taxonomy = _seeded(service, container)
    by_slug = service.get(f"/service/taxonomies/by-slug/{SLUG}/active", headers=KEY)
    by_id = service.get(f"/service/taxonomies/{taxonomy.id}/active", headers=KEY)
    assert by_slug.status_code == 200, by_slug.text
    assert by_slug.json() == by_id.json()
    assert by_slug.json()["terms"] == EXPECTED_TERMS


def test_a_validated_version_is_read_by_slug_and_number(
    service: TestClient, container: Container
) -> None:
    taxonomy = _seeded(service, container, active=False)
    response = service.get(f"/service/taxonomies/by-slug/{SLUG}/versions/1", headers=KEY)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["taxonomy_id"], body["slug"], body["version"], body["status"]) == (
        str(taxonomy.id),
        SLUG,
        1,
        "validated",
    )
    assert body["terms"] == EXPECTED_TERMS


def test_by_slug_what_does_not_exist_or_is_not_validated_is_404(
    service: TestClient, container: Container
) -> None:
    _seeded(service, container, active=False)
    with TestClient(create_app(container), headers=AUTH) as user:
        create(user, slug="drafted")
        pending_id = create(user, slug="pending")["taxonomy"]["id"]
        through_validation(user, container, pending_id, 1, complete=False)
    unknown = service.get("/service/taxonomies/by-slug/nothing/active", headers=KEY)
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "no taxonomy with the slug 'nothing'"}
    for path in (
        "/service/taxonomies/by-slug/nothing/versions/1",
        f"/service/taxonomies/by-slug/{SLUG}/active",  # validated but not active
        f"/service/taxonomies/by-slug/{SLUG}/versions/2",
        "/service/taxonomies/by-slug/drafted/versions/1",
        "/service/taxonomies/by-slug/pending/versions/1",
        "/service/taxonomies/by-slug/drafted/active",
    ):
        assert service.get(path, headers=KEY).status_code == 404, path


@pytest.mark.parametrize("headers", [{}, {"X-Api-Key": "wrong"}, AUTH])
def test_by_slug_without_the_right_key_it_is_401(
    service: TestClient, container: Container, headers: dict[str, str]
) -> None:
    _seeded(service, container)
    for path in (
        f"/service/taxonomies/by-slug/{SLUG}/active",
        f"/service/taxonomies/by-slug/{SLUG}/versions/1",
        "/service/taxonomies/by-slug/nothing/active",
    ):
        response = service.get(path, headers=headers)
        assert response.status_code == 401, path
