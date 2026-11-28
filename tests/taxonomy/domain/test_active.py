from uuid import uuid4

import pytest

from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    InvalidValue,
    VersionNotActivatable,
    VersionNotDeprecatable,
)
from taxonomy.domain.model.version import TaxonomyVersion, VersionStatus
from tests.taxonomy.domain.builders import LATER, NOW, a_stage, a_taxonomy, a_version


def test_a_validated_version_becomes_active() -> None:
    taxonomy = a_taxonomy()
    v1 = a_version(taxonomy.id, status=VersionStatus.VALIDATED)
    taxonomy.set_active(v1, now=LATER)
    assert taxonomy.active_version_id == v1.id
    assert taxonomy.updated_at == LATER


def test_rolling_back_to_an_earlier_validated_version() -> None:
    taxonomy = a_taxonomy()
    v1 = a_version(taxonomy.id, status=VersionStatus.VALIDATED)
    v2 = a_version(taxonomy.id, version=2, status=VersionStatus.VALIDATED)
    taxonomy.set_active(v2, now=NOW)
    taxonomy.set_active(v1, now=LATER)
    assert taxonomy.active_version_id == v1.id


def test_the_active_version_can_be_cleared() -> None:
    taxonomy = a_taxonomy()
    taxonomy.set_active(a_version(taxonomy.id, status=VersionStatus.VALIDATED), now=NOW)
    taxonomy.set_active(None, now=LATER)
    assert taxonomy.active_version_id is None


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_an_open_version_cannot_become_active(status: VersionStatus) -> None:
    taxonomy = a_taxonomy()
    with pytest.raises(VersionNotActivatable):
        taxonomy.set_active(a_version(taxonomy.id, status=status), now=NOW)
    assert taxonomy.active_version_id is None


def test_another_taxonomys_version_cannot_become_active() -> None:
    with pytest.raises(InvalidValue):
        a_taxonomy().set_active(a_version(status=VersionStatus.VALIDATED), now=NOW)


def test_a_deprecated_version_cannot_become_active() -> None:
    taxonomy = a_taxonomy()
    v1 = a_version(taxonomy.id, status=VersionStatus.VALIDATED)
    v1.deprecate(now=LATER, active_version_id=None)
    assert v1.is_deprecated and v1.deprecated_at == LATER
    assert v1.summary().deprecated_at == LATER
    with pytest.raises(VersionNotActivatable):
        taxonomy.set_active(v1, now=NOW)


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_only_a_validated_version_is_deprecated(status: VersionStatus) -> None:
    version = a_version(status=status)
    with pytest.raises(VersionNotDeprecatable):
        version.deprecate(now=NOW, active_version_id=None)
    assert not version.is_deprecated


def test_the_active_version_cannot_be_deprecated() -> None:
    taxonomy = a_taxonomy()
    v1 = a_version(taxonomy.id, status=VersionStatus.VALIDATED)
    taxonomy.set_active(v1, now=NOW)
    with pytest.raises(ActiveVersionDeprecation):
        v1.deprecate(now=LATER, active_version_id=taxonomy.active_version_id)
    taxonomy.set_active(None, now=LATER)
    v1.deprecate(now=LATER, active_version_id=taxonomy.active_version_id)
    assert v1.is_deprecated


def test_deprecating_twice_keeps_the_first_date() -> None:
    v1 = a_version(status=VersionStatus.VALIDATED)
    v1.deprecate(now=NOW, active_version_id=None)
    v1.deprecate(now=LATER, active_version_id=None)
    assert v1.deprecated_at == NOW


def test_only_a_validated_version_is_stored_deprecated() -> None:
    with pytest.raises(InvalidValue):
        TaxonomyVersion(
            id=uuid4(),
            taxonomy_id=uuid4(),
            version=1,
            label=None,
            status=VersionStatus.IN_VALIDATION,
            created_at=NOW,
            validated_at=None,
            validation=a_stage(signed=False),
            deprecated_at=LATER,
        )
