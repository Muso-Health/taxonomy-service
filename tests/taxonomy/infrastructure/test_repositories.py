"""One contract, two adapters: the in-memory store and PostgreSQL behave the same."""

from uuid import uuid4

import pytest

from taxonomy.application.ports.persistence import Persistence
from taxonomy.domain.errors import DuplicateVersion, SlugAlreadyUsed, VersionAlreadyOpen
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, VersionStatus
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.taxonomy.domain.builders import NOW, a_taxonomy, a_version, label


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.integration)])
def persistence(request: pytest.FixtureRequest) -> Persistence:
    if request.param == "memory":
        return InMemoryPersistence()
    return PostgresPersistence(request.getfixturevalue("db_engine"))


class Boom(Exception):
    pass


async def test_a_taxonomy_round_trips_with_its_countries(persistence: Persistence) -> None:
    taxonomy = a_taxonomy(countries=frozenset({"ML", "CI"}))
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
    async with persistence.reading() as repos:
        found = await repos.taxonomies.get(taxonomy.id)
        assert await repos.taxonomies.get(uuid4()) is None
    assert found is not None
    assert (found.id, found.slug, found.name, found.description) == (
        taxonomy.id,
        "icd-10",
        "ICD-10",
        "Diagnoses",
    )
    assert found.countries == frozenset({"ML", "CI"})
    assert found.content_owner_team_id == taxonomy.content_owner_team_id
    assert found.active_version_id is None
    assert (found.created_at, found.updated_at) == (NOW, NOW)


async def test_a_slug_is_unique(persistence: Persistence) -> None:
    async with persistence.writing() as repos:
        await repos.taxonomies.add(a_taxonomy(slug="icd-10"))
    with pytest.raises(SlugAlreadyUsed):
        async with persistence.writing() as repos:
            await repos.taxonomies.add(a_taxonomy(slug="icd-10"))
    async with persistence.writing() as repos:
        await repos.taxonomies.add(a_taxonomy(slug=None))
        await repos.taxonomies.add(a_taxonomy(slug=None))
    async with persistence.reading() as repos:
        assert len(await repos.taxonomies.list()) == 3


async def test_listing_filters_by_country_and_slug(persistence: Persistence) -> None:
    mali = a_taxonomy(slug="mali", countries=frozenset({"ML"}))
    both = a_taxonomy(slug="both", countries=frozenset({"ML", "CI"}))
    everywhere = a_taxonomy(slug="everywhere", countries=frozenset())
    async with persistence.writing() as repos:
        for taxonomy in (mali, both, everywhere):
            await repos.taxonomies.add(taxonomy)
    async with persistence.reading() as repos:
        all_ = await repos.taxonomies.list()
        in_ci = await repos.taxonomies.list(country="CI")
        in_ml = await repos.taxonomies.list(country="ML")
        by_slug = await repos.taxonomies.list(slug="both")
        combined = await repos.taxonomies.list(country="CI", slug="mali")
    assert sorted(t.slug or "" for t in all_) == ["both", "everywhere", "mali"]
    assert sorted(t.slug or "" for t in in_ci) == ["both", "everywhere"]
    assert sorted(t.slug or "" for t in in_ml) == ["both", "everywhere", "mali"]
    assert [t.id for t in by_slug] == [both.id]
    assert combined == []


async def test_a_failed_write_leaves_nothing_behind(persistence: Persistence) -> None:
    taxonomy = a_taxonomy()
    with pytest.raises(Boom):
        async with persistence.writing() as repos:
            await repos.taxonomies.add(taxonomy)
            await repos.versions.add(a_version(taxonomy.id))
            raise Boom
    async with persistence.reading() as repos:
        assert await repos.taxonomies.get(taxonomy.id) is None
        assert await repos.versions.summaries(taxonomy.id) == []


async def _stored_taxonomy(persistence: Persistence) -> TaxonomyVersion:
    taxonomy = a_taxonomy()
    draft = TaxonomyVersion.first_draft(id=uuid4(), taxonomy_id=taxonomy.id, now=NOW)
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(draft)
    return draft


async def test_a_version_round_trips_with_its_term_tree(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    root = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[label("Alpha")])
    fields = [label("Alpha un"), label("Alfa", "bm"), Field("definition", None, "Def")]
    draft.add_term(id=uuid4(), code="A1", parent_id=root.id, fields=fields)
    draft.add_term(id=uuid4(), code="B", parent_id=None, position=4, fields=[])
    async with persistence.writing() as repos:
        await repos.versions.save(draft)
    async with persistence.reading() as repos:
        found = await repos.versions.get(draft.taxonomy_id, 1)
        by_id = await repos.versions.get_by_id(draft.id)
        assert await repos.versions.get(draft.taxonomy_id, 2) is None
    assert found is not None and by_id is not None
    assert found.terms == draft.terms == by_id.terms
    assert (found.id, found.status, found.label, found.created_at) == (
        draft.id,
        VersionStatus.DRAFT,
        None,
        NOW,
    )
    assert found.term_by_code("A1").fields == tuple(fields)


async def test_edits_and_subtree_removals_are_saved(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    a = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    a1 = draft.add_term(id=uuid4(), code="A1", parent_id=a.id, fields=[])
    draft.add_term(id=uuid4(), code="A11", parent_id=a1.id, fields=[])
    b = draft.add_term(id=uuid4(), code="B", parent_id=None, fields=[])
    async with persistence.writing() as repos:
        await repos.versions.save(draft)

    async with persistence.writing() as repos:
        loaded = await repos.versions.get(draft.taxonomy_id, 1)
        assert loaded is not None
        loaded.edit_term(b.id, code="B2", fields=[label("Beta")])
        loaded.remove_term(a1.id)
        c = loaded.add_term(id=uuid4(), code="C", parent_id=b.id, fields=[])
        loaded.edit_term(a.id, parent_id=c.id)
        await repos.versions.save(loaded)

    async with persistence.reading() as repos:
        found = await repos.versions.get(draft.taxonomy_id, 1)
    assert found is not None
    assert [(t.code, t.parent_id) for t in found.terms] == [
        ("B2", None),
        ("C", b.id),
        ("A", c.id),
    ]
    assert found.term_by_code("B2").fields == (label("Beta"),)


async def test_summaries_list_versions_in_order(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    second = a_version(draft.taxonomy_id, version=2, status=VersionStatus.VALIDATED)
    async with persistence.writing() as repos:
        await repos.versions.add(second)
    async with persistence.reading() as repos:
        summaries = await repos.versions.summaries(draft.taxonomy_id)
    assert [(s.version, s.status) for s in summaries] == [
        (1, VersionStatus.DRAFT),
        (2, VersionStatus.VALIDATED),
    ]
    assert summaries[1].validated_at is not None


async def test_the_store_refuses_a_second_open_version(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    with pytest.raises(VersionAlreadyOpen):
        async with persistence.writing() as repos:
            await repos.versions.add(a_version(draft.taxonomy_id, version=2))


async def test_the_store_refuses_a_duplicate_version_number(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    with pytest.raises(DuplicateVersion):
        async with persistence.writing() as repos:
            await repos.versions.add(
                a_version(draft.taxonomy_id, version=1, status=VersionStatus.VALIDATED)
            )


async def test_codes_can_be_swapped_in_one_save(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    a = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    b = draft.add_term(id=uuid4(), code="B", parent_id=None, fields=[])
    async with persistence.writing() as repos:
        await repos.versions.save(draft)
    async with persistence.writing() as repos:
        loaded = await repos.versions.get(draft.taxonomy_id, 1)
        assert loaded is not None
        loaded.edit_term(a.id, code="T")
        loaded.edit_term(b.id, code="A")
        loaded.edit_term(a.id, code="B")
        await repos.versions.save(loaded)
    async with persistence.reading() as repos:
        found = await repos.versions.get(draft.taxonomy_id, 1)
    assert found is not None
    assert (found.term(a.id).code, found.term(b.id).code) == ("B", "A")
