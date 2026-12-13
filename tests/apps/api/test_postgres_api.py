"""The API end to end on PostgreSQL: the same routes, the real adapters."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from apps.api.app import create_app
from config.container import Container
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.apps.api.conftest import AUTH, TEAM, entra_verifier
from tests.support import OID, bearer

pytestmark = pytest.mark.integration


@pytest.fixture
def membership() -> InMemoryMembership:
    """The caller (OID) is a member of TEAM, so it may edit drafts."""
    membership = InMemoryMembership()
    membership.grant(OID, UUID(TEAM))
    return membership


@pytest.fixture
async def api(
    db_engine: AsyncEngine, membership: InMemoryMembership
) -> AsyncIterator[httpx.AsyncClient]:
    container = Container(entra_verifier(), PostgresPersistence(db_engine), membership=membership)
    transport = httpx.ASGITransport(app=create_app(container))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers=AUTH
    ) as client:
        yield client


async def _json(response: httpx.Response, code: int) -> Any:
    assert response.status_code == code, response.text
    return response.json()


async def test_create_edit_and_read_a_draft(api: httpx.AsyncClient) -> None:
    created = await _json(
        await api.post(
            "/taxonomies",
            json={"slug": "icd", "name": "ICD", "countries": ["ML"], "content_owner_team_id": TEAM},
        ),
        201,
    )
    tid = created["taxonomy"]["id"]
    assert created["draft"]["version"] == 1
    terms = f"/taxonomies/{tid}/versions/1/terms"
    label = {"key": "label", "lang": "fr", "value": "Alpha"}
    a = (await _json(await api.post(terms, json={"code": "A", "fields": [label]}), 201))["id"]
    a1 = (await _json(await api.post(terms, json={"code": "A1", "parent_id": a}), 201))["id"]
    await _json(await api.post(terms, json={"code": "B"}), 201)
    assert (await api.post(terms, json={"code": "B"})).status_code == 409
    await _json(await api.patch(f"{terms}/{a1}", json={"position": 4}), 200)
    assert (await api.delete(f"{terms}/{a}")).status_code == 204

    content = await _json(await api.get(f"/taxonomies/{tid}/versions/1"), 200)
    assert [(t["code"], t["children"]) for t in content["terms"]] == [("B", [])]
    listed = await _json(await api.get("/taxonomies", params={"country": "CI"}), 200)
    assert listed["items"] == []
    assert (await api.get(f"/taxonomies/{tid}/active")).status_code == 404
    assert (await api.post(f"/taxonomies/{tid}/drafts", json={})).status_code == 409


async def test_validated_versions_are_immutable_activated_and_rolled_back(
    api: httpx.AsyncClient, membership: InMemoryMembership
) -> None:
    membership.grant(OID, UUID(TEAM))
    created = await _json(
        await api.post(
            "/taxonomies", json={"slug": "t", "name": "T", "content_owner_team_id": TEAM}
        ),
        201,
    )
    tid = created["taxonomy"]["id"]
    terms = f"/taxonomies/{tid}/versions/1/terms"
    a = (await _json(await api.post(terms, json={"code": "A"}), 201))["id"]
    submitted = await _json(await api.post(f"/taxonomies/{tid}/versions/1/submit"), 200)
    assert submitted["status"] == "validated"
    assert (await api.post(terms, json={"code": "B"})).status_code == 409
    assert (await api.patch(f"{terms}/{a}", json={"position": 3})).status_code == 409
    assert (await api.delete(f"{terms}/{a}")).status_code == 409

    await _json(await api.post(f"/taxonomies/{tid}/active", json={"version": 1}), 200)
    active = await _json(await api.get(f"/taxonomies/{tid}/active"), 200)
    assert [t["code"] for t in active["terms"]] == ["A"]

    draft = await _json(
        await api.post(f"/taxonomies/{tid}/drafts", json={"copy_from_version": 1}), 201
    )
    assert draft["version"] == 2
    await _json(await api.post(f"/taxonomies/{tid}/versions/2/terms", json={"code": "B"}), 201)
    await _json(await api.post(f"/taxonomies/{tid}/versions/2/submit"), 200)
    await _json(await api.post(f"/taxonomies/{tid}/active", json={"version": 2}), 200)
    active = await _json(await api.get(f"/taxonomies/{tid}/active"), 200)
    assert [t["code"] for t in active["terms"]] == ["A", "B"]

    # Roll back, then deprecate the newer version: it cannot come back.
    await _json(await api.post(f"/taxonomies/{tid}/active", json={"version": 1}), 200)
    deprecated = await _json(await api.post(f"/taxonomies/{tid}/versions/2/deprecate"), 200)
    assert deprecated["deprecated_at"] is not None
    refused = await api.post(f"/taxonomies/{tid}/active", json={"version": 2})
    assert refused.status_code == 409
    assert (await api.post(f"/taxonomies/{tid}/versions/1/deprecate")).status_code == 409


async def test_submit_sign_and_guard_on_postgres(
    api: httpx.AsyncClient, membership: InMemoryMembership
) -> None:
    membership.grant(OID, UUID(TEAM))
    membership.grant("second", UUID(TEAM))
    created = await _json(
        await api.post(
            "/taxonomies",
            json={
                "slug": "t",
                "name": "T",
                "countries": ["ML", "CI"],
                "content_owner_team_id": TEAM,
                "required_signatures": 2,
            },
        ),
        201,
    )
    tid = created["taxonomy"]["id"]
    submitted = await _json(await api.post(f"/taxonomies/{tid}/versions/1/submit"), 200)
    assert [s["signer_oid"] for s in submitted["stage"]["signatures"]] == [OID]
    assert submitted["stage"]["countries"] == ["CI", "ML"]
    patch = await api.patch(f"/taxonomies/{tid}", json={"countries": ["SN"]})
    assert patch.status_code == 409
    assert (await api.post(f"/taxonomies/{tid}/versions/1/signatures")).status_code == 409
    signed = await _json(
        await api.post(f"/taxonomies/{tid}/versions/1/signatures", headers=bearer("second")),
        200,
    )
    assert signed["status"] == "validated"
    stored = await _json(await api.get(f"/taxonomies/{tid}/versions/1/validation"), 200)
    assert stored == signed
    await _json(await api.patch(f"/taxonomies/{tid}", json={"countries": ["SN"]}), 200)
