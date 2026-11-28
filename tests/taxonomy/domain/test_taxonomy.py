from uuid import uuid4

import pytest

from taxonomy.domain.errors import InvalidValue
from taxonomy.domain.model.taxonomy import Taxonomy
from tests.taxonomy.domain.builders import NOW, TEAM, a_taxonomy


def test_a_new_taxonomy_has_no_active_version_and_its_timestamps() -> None:
    taxonomy = a_taxonomy()
    assert taxonomy.active_version_id is None
    assert taxonomy.created_at == taxonomy.updated_at == NOW
    assert taxonomy.countries == frozenset({"ML"})


def test_no_countries_means_all_countries() -> None:
    everywhere = a_taxonomy(countries=frozenset())
    assert everywhere.applies_to("ML")
    assert everywhere.applies_to("ci")


def test_listed_countries_restrict_the_taxonomy() -> None:
    mali_only = a_taxonomy(countries=frozenset({"ML"}))
    assert mali_only.applies_to("ml")
    assert not mali_only.applies_to("CI")


def test_a_name_is_required() -> None:
    with pytest.raises(InvalidValue):
        Taxonomy.create(
            id=uuid4(),
            slug=None,
            name="  ",
            description="",
            countries=frozenset(),
            content_owner_team_id=TEAM,
            now=NOW,
        )


def test_the_name_and_description_are_trimmed() -> None:
    taxonomy = Taxonomy.create(
        id=uuid4(),
        slug=None,
        name=" ICD ",
        description=" d ",
        countries=frozenset(),
        content_owner_team_id=TEAM,
        now=NOW,
    )
    assert (taxonomy.name, taxonomy.description, taxonomy.slug) == ("ICD", "d", None)


def test_one_signature_is_required_by_default() -> None:
    taxonomy = Taxonomy.create(
        id=uuid4(),
        slug=None,
        name="T",
        description="",
        countries=frozenset(),
        content_owner_team_id=TEAM,
        now=NOW,
    )
    assert taxonomy.required_signatures == 1


def test_at_least_one_signature_is_required() -> None:
    with pytest.raises(InvalidValue):
        a_taxonomy(required_signatures=0)
