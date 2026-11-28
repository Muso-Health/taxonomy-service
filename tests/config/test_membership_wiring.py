from uuid import uuid4

import pytest

from config.container import membership_for
from config.settings import Settings
from taxonomy.infrastructure.acl.dev_personas import persona


@pytest.fixture(autouse=True)
def _not_on_cloud_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("CLOUD_RUN_JOB", raising=False)


async def test_in_dev_mode_admin_and_editor_cover_every_team_the_reader_none() -> None:
    membership = membership_for(Settings(_env_file=None, auth_mode="dev"))
    for name in ("admin", "editor"):
        assert await membership.covers(persona(name).oid, uuid4(), frozenset({"ML"}))
        assert await membership.covers(persona(name).oid, uuid4(), frozenset())
    assert not await membership.covers(persona("reader").oid, uuid4(), frozenset({"ML"}))


async def test_without_the_catalog_adapter_nobody_covers_anything() -> None:
    settings = Settings(_env_file=None, entra_tenant_id="t", entra_client_id="c")
    membership = membership_for(settings)
    assert not await membership.covers("anyone", uuid4(), frozenset())
