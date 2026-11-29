"""The seed use case: a taxonomy entered as an already validated, active version 1, its
groups as root terms and their categories beneath, idempotent on the slug."""

from datetime import datetime
from uuid import UUID

import pytest

from taxonomy.application.ports.persistence import Persistence
from taxonomy.application.seed import (
    SeedCategory,
    SeedGroup,
    SeedOutcome,
    SeedTaxonomy,
    SeedTaxonomyHandler,
)
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import VersionStatus
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.taxonomy.domain.builders import NOW, TEAM, a_taxonomy


class FixedClock:
    def now(self) -> datetime:
        return NOW


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def persistence(request: pytest.FixtureRequest) -> Persistence:
    if request.param == "memory":
        return InMemoryPersistence()
    return PostgresPersistence(request.getfixturevalue("db_engine"))


def category(code: str, *tags: str) -> SeedCategory:
    return SeedCategory(
        code=code,
        label_fr=f"Libellé {code}",
        provenance_tags=tags,
        definition=f"Definition {code}",
        inclusion=f"Inclusion {code}",
        exclusion=f"Exclusion {code}",
        example=f"Example {code}",
    )


SEED = SeedTaxonomy(
    slug="community-feedback-categories",
    name="Community feedback categories",
    description="Feedback categories",
    countries=frozenset({"ML"}),
    content_owner_team_id=TEAM,
    required_signatures=1,
    source="Framework, merged v2",
    groups=(
        SeedGroup(
            code="clinical_health",
            label_fr="Santé clinique",
            description="Clinical conditions",
            categories=(category("maternal", "FocusGroup"), category("child_illness")),
        ),
        SeedGroup(
            code="other",
            label_fr="Autre",
            description="Anything else",
            categories=(category("other", "Barriere", "FocusGroup"),),
        ),
    ),
)


async def seed(persistence: Persistence, command: SeedTaxonomy = SEED) -> SeedOutcome:
    async with persistence.writing() as repos:
        return await SeedTaxonomyHandler(repos.taxonomies, repos.versions, FixedClock())(command)


async def _taxonomy_id(persistence: Persistence) -> UUID:
    async with persistence.reading() as repos:
        [taxonomy] = await repos.taxonomies.list(slug=SEED.slug)
    return taxonomy.id


async def test_the_taxonomy_is_created_from_the_seed(persistence: Persistence) -> None:
    outcome = await seed(persistence)
    assert outcome.created
    assert (outcome.slug, outcome.version, outcome.groups, outcome.categories) == (
        SEED.slug,
        1,
        2,
        3,
    )
    async with persistence.reading() as repos:
        taxonomy = await repos.taxonomies.get(outcome.taxonomy_id)
    assert taxonomy is not None
    assert (taxonomy.slug, taxonomy.name, taxonomy.description) == (
        SEED.slug,
        SEED.name,
        SEED.description,
    )
    assert taxonomy.countries == frozenset({"ML"})
    assert (taxonomy.content_owner_team_id, taxonomy.required_signatures) == (TEAM, 1)


async def test_version_1_is_validated_and_active_without_signatures(
    persistence: Persistence,
) -> None:
    outcome = await seed(persistence)
    async with persistence.reading() as repos:
        taxonomy = await repos.taxonomies.get(outcome.taxonomy_id)
        version = await repos.versions.get(outcome.taxonomy_id, 1)
        summaries = await repos.versions.summaries(outcome.taxonomy_id)
    assert taxonomy is not None and version is not None
    assert [s.version for s in summaries] == [1]
    assert version.status is VersionStatus.VALIDATED
    assert version.validated_at == NOW
    assert version.validation is None  # no stage, no signature
    assert version.author_oid is None
    assert version.label == "Framework, merged v2"
    assert taxonomy.active_version_id == version.id


async def test_groups_are_root_terms_in_file_order(persistence: Persistence) -> None:
    outcome = await seed(persistence)
    async with persistence.reading() as repos:
        version = await repos.versions.get(outcome.taxonomy_id, 1)
    assert version is not None
    roots = version.children_of(None)
    assert [(t.code, t.position) for t in roots] == [("clinical_health", 0), ("other", 1)]
    assert roots[0].fields == (
        Field(key="label", lang="fr", value="Santé clinique"),
        Field(key="description", lang="en", value="Clinical conditions"),
    )


async def test_categories_sit_under_their_group_in_file_order(persistence: Persistence) -> None:
    outcome = await seed(persistence)
    async with persistence.reading() as repos:
        version = await repos.versions.get(outcome.taxonomy_id, 1)
    assert version is not None
    clinical = version.term_at("clinical_health")
    children = version.children_of(clinical.id)
    assert [(t.code, t.position) for t in children] == [("maternal", 0), ("child_illness", 1)]
    assert children[0].fields == (
        Field(key="label", lang="fr", value="Libellé maternal"),
        Field(key="definition", lang="en", value="Definition maternal"),
        Field(key="inclusion", lang="en", value="Inclusion maternal"),
        Field(key="exclusion", lang="en", value="Exclusion maternal"),
        Field(key="example", lang="en", value="Example maternal"),
        Field(key="provenance_tag", lang=None, value="FocusGroup"),
    )
    assert [f.key for f in children[1].fields] == [
        "label",
        "definition",
        "inclusion",
        "exclusion",
        "example",
    ]
    assert version.children_of(children[0].id) == ()


async def test_the_group_and_the_category_other_keep_their_shared_code(
    persistence: Persistence,
) -> None:
    outcome = await seed(persistence)
    async with persistence.reading() as repos:
        version = await repos.versions.get(outcome.taxonomy_id, 1)
    assert version is not None
    group, nested = version.term_at("other"), version.term_at("other", "other")
    assert group.parent_id is None
    assert nested.parent_id == group.id
    assert [f.value for f in nested.fields if f.key == "provenance_tag"] == [
        "Barriere",
        "FocusGroup",
    ]


async def test_seeding_again_changes_nothing(persistence: Persistence) -> None:
    first = await seed(persistence)
    async with persistence.reading() as repos:
        before = await repos.versions.get(first.taxonomy_id, 1)
    again = await seed(persistence)
    assert not again.created
    assert again.taxonomy_id == first.taxonomy_id
    async with persistence.reading() as repos:
        after = await repos.versions.get(first.taxonomy_id, 1)
        summaries = await repos.versions.summaries(first.taxonomy_id)
        everything = await repos.taxonomies.list()
    assert before is not None and after is not None
    assert after.terms == before.terms
    assert [s.version for s in summaries] == [1]
    assert len(everything) == 1


async def test_an_existing_taxonomy_with_the_slug_is_left_alone(persistence: Persistence) -> None:
    existing = a_taxonomy(slug=SEED.slug)
    async with persistence.writing() as repos:
        await repos.taxonomies.add(existing)
    outcome = await seed(persistence)
    assert not outcome.created
    assert outcome.taxonomy_id == existing.id
    async with persistence.reading() as repos:
        found = await repos.taxonomies.get(existing.id)
        summaries = await repos.versions.summaries(existing.id)
    assert found is not None
    assert (found.name, found.active_version_id) == (existing.name, None)
    assert summaries == []
