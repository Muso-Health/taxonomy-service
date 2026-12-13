from uuid import uuid4

import pytest

from taxonomy.domain.errors import InvalidValue, ValidationInProgress
from taxonomy.domain.model.taxonomy import Taxonomy
from tests.taxonomy.domain.builders import LATER, NOW, TEAM, a_taxonomy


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
            slug="t",
            name="  ",
            description="",
            countries=frozenset(),
            content_owner_team_id=TEAM,
            now=NOW,
        )


def test_the_name_and_description_are_trimmed() -> None:
    taxonomy = Taxonomy.create(
        id=uuid4(),
        slug="icd",
        name=" ICD ",
        description=" d ",
        countries=frozenset(),
        content_owner_team_id=TEAM,
        now=NOW,
    )
    assert (taxonomy.name, taxonomy.description, taxonomy.slug) == ("ICD", "d", "icd")


@pytest.mark.parametrize("bad", [None, "", "ICD 10", "-icd"])
def test_a_slug_is_required_and_valid(bad: str | None) -> None:
    with pytest.raises(InvalidValue):
        Taxonomy.create(
            id=uuid4(),
            slug=bad,  # type: ignore[arg-type]
            name="T",
            description="",
            countries=frozenset(),
            content_owner_team_id=TEAM,
            now=NOW,
        )


def test_revising_cannot_touch_the_slug() -> None:
    taxonomy = a_taxonomy()
    with pytest.raises(TypeError):
        taxonomy.revise(now=LATER, validation_in_progress=False, slug="other")  # type: ignore[call-arg]
    assert taxonomy.slug == "icd-10"


def test_one_signature_is_required_by_default() -> None:
    taxonomy = Taxonomy.create(
        id=uuid4(),
        slug="t",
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


def test_revising_changes_what_is_given_and_the_update_time() -> None:
    taxonomy = a_taxonomy()
    other = uuid4()
    taxonomy.revise(
        now=LATER,
        validation_in_progress=False,
        name=" New ",
        countries=frozenset({"ci"}),
        content_owner_team_id=other,
        required_signatures=2,
    )
    assert (taxonomy.name, taxonomy.countries, taxonomy.content_owner_team_id) == (
        "New",
        frozenset({"CI"}),
        other,
    )
    assert (taxonomy.required_signatures, taxonomy.slug, taxonomy.updated_at) == (
        2,
        "icd-10",
        LATER,
    )
    assert taxonomy.description == "Diagnoses"


def test_team_and_countries_are_frozen_while_a_version_is_in_validation() -> None:
    taxonomy = a_taxonomy()
    with pytest.raises(ValidationInProgress):
        taxonomy.revise(now=LATER, validation_in_progress=True, content_owner_team_id=uuid4())
    with pytest.raises(ValidationInProgress):
        taxonomy.revise(now=LATER, validation_in_progress=True, countries=frozenset())
    assert (taxonomy.content_owner_team_id, taxonomy.countries) == (TEAM, frozenset({"ML"}))
    taxonomy.revise(
        now=LATER,
        validation_in_progress=True,
        name="Renamed",
        countries=frozenset({"ml"}),
        content_owner_team_id=TEAM,
    )
    assert taxonomy.name == "Renamed"


def test_a_revision_is_validated_before_anything_changes() -> None:
    taxonomy = a_taxonomy()
    with pytest.raises(InvalidValue):
        taxonomy.revise(now=LATER, validation_in_progress=False, name="X", required_signatures=0)
    assert taxonomy.name == "ICD-10"
