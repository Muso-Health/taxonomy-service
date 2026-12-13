"""One contract, two adapters: the in-memory store and PostgreSQL behave the same."""

from uuid import uuid4

import pytest

from taxonomy.application.ports.persistence import Persistence
from taxonomy.domain.errors import (
    DuplicateVersion,
    PromptKeyAlreadyUsed,
    SlugAlreadyUsed,
    VersionAlreadyOpen,
)
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from tests.taxonomy.domain.builders import (
    LATER,
    NOW,
    a_taxonomy,
    a_version,
    label,
    unique_slug,
)
from tests.taxonomy.domain.prompt_builders import BODY, a_prompt, a_prompt_version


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
        await repos.taxonomies.add(a_taxonomy(slug="icd-11"))
    async with persistence.reading() as repos:
        assert len(await repos.taxonomies.list()) == 2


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
    assert found.term_at("A", "A1").fields == tuple(fields)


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
        loaded.edit_term(b.id, fields=[label("Beta")])
        loaded.remove_term(a1.id)
        c = loaded.add_term(id=uuid4(), code="C", parent_id=b.id, fields=[])
        loaded.edit_term(a.id, parent_id=c.id)
        await repos.versions.save(loaded)

    async with persistence.reading() as repos:
        found = await repos.versions.get(draft.taxonomy_id, 1)
    assert found is not None
    assert [(t.code, t.parent_id) for t in found.terms] == [
        ("B", None),
        ("C", b.id),
        ("A", c.id),
    ]
    assert found.term_at("B").fields == (label("Beta"),)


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


async def test_same_code_terms_can_swap_parents_in_one_save(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    a = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    b = draft.add_term(id=uuid4(), code="B", parent_id=None, fields=[])
    xa = draft.add_term(id=uuid4(), code="X", parent_id=a.id, fields=[])
    xb = draft.add_term(id=uuid4(), code="X", parent_id=b.id, fields=[])
    async with persistence.writing() as repos:
        await repos.versions.save(draft)
    async with persistence.writing() as repos:
        loaded = await repos.versions.get(draft.taxonomy_id, 1)
        assert loaded is not None
        loaded.edit_term(xa.id, parent_id=None)
        loaded.edit_term(xb.id, parent_id=a.id)
        loaded.edit_term(xa.id, parent_id=b.id)
        await repos.versions.save(loaded)
    async with persistence.reading() as repos:
        found = await repos.versions.get(draft.taxonomy_id, 1)
    assert found is not None
    assert (found.term(xa.id).parent_id, found.term(xb.id).parent_id) == (b.id, a.id)


async def test_required_signatures_and_author_round_trip(persistence: Persistence) -> None:
    taxonomy = a_taxonomy(required_signatures=3)
    draft = TaxonomyVersion.first_draft(
        id=uuid4(),
        taxonomy_id=taxonomy.id,
        now=NOW,
        author_oid="the-author",
        author_display_name="The Author",
    )
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(draft)
    async with persistence.reading() as repos:
        found = await repos.taxonomies.get(taxonomy.id)
        version = await repos.versions.get(taxonomy.id, 1)
        summaries = await repos.versions.summaries(taxonomy.id)
    assert found is not None and found.required_signatures == 3
    assert version is not None and version.author_oid == "the-author"
    assert version.author_display_name == "The Author"
    assert (summaries[0].author_oid, summaries[0].author_display_name) == (
        "the-author",
        "The Author",
    )


async def test_a_validation_and_its_signatures_round_trip(persistence: Persistence) -> None:
    taxonomy = a_taxonomy(countries=frozenset({"ML", "CI"}), required_signatures=2)
    draft = TaxonomyVersion.first_draft(
        id=uuid4(),
        taxonomy_id=taxonomy.id,
        now=NOW,
        author_oid="author",
        author_display_name="The Author",
    )
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(draft)

    async with persistence.writing() as repos:
        loaded = await repos.versions.get(taxonomy.id, 1)
        assert loaded is not None
        loaded.submit(stage_id=uuid4(), taxonomy=taxonomy, now=NOW, author_covers=True)
        await repos.versions.save(loaded)
    async with persistence.reading() as repos:
        submitted = await repos.versions.get(taxonomy.id, 1)
    assert submitted is not None and submitted.validation is not None
    assert submitted.status is VersionStatus.IN_VALIDATION
    assert submitted.validation.countries == frozenset({"ML", "CI"})
    assert [(s.signer_oid, s.signer_display_name) for s in submitted.validation.signatures] == [
        ("author", "The Author")
    ]

    async with persistence.writing() as repos:
        loaded = await repos.versions.get(taxonomy.id, 1)
        assert loaded is not None
        loaded.sign(signer_oid="second", now=NOW, covers=True)
        await repos.versions.save(loaded)
    async with persistence.reading() as repos:
        validated = await repos.versions.get(taxonomy.id, 1)
    assert validated is not None and validated.validation is not None
    assert validated.status is VersionStatus.VALIDATED
    assert validated.validated_at == NOW
    assert validated.validation == loaded.validation
    assert [(s.signer_oid, s.signer_display_name) for s in validated.validation.signatures] == [
        ("author", "The Author"),
        ("second", None),
    ]


async def test_a_taxonomy_change_is_saved(persistence: Persistence) -> None:
    taxonomy = a_taxonomy(slug="first", countries=frozenset({"ML"}))
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.taxonomies.add(a_taxonomy(slug="taken"))
    taxonomy.revise(
        now=NOW,
        validation_in_progress=False,
        countries=frozenset({"CI", "SN"}),
        required_signatures=2,
    )
    async with persistence.writing() as repos:
        await repos.taxonomies.save(taxonomy)
    async with persistence.reading() as repos:
        found = await repos.taxonomies.get(taxonomy.id)
    assert found is not None
    assert (found.slug, found.countries, found.required_signatures) == (
        "first",
        frozenset({"CI", "SN"}),
        2,
    )


async def test_saving_never_changes_the_slug(persistence: Persistence) -> None:
    taxonomy = a_taxonomy(slug="first")
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.taxonomies.add(a_taxonomy(slug="taken"))
    taxonomy.slug = "taken"
    async with persistence.writing() as repos:
        await repos.taxonomies.save(taxonomy)
    async with persistence.reading() as repos:
        found = await repos.taxonomies.get(taxonomy.id)
    assert found is not None and found.slug == "first"


async def test_the_active_pointer_and_deprecation_are_saved(persistence: Persistence) -> None:
    taxonomy = a_taxonomy()
    v1 = a_version(taxonomy.id, status=VersionStatus.VALIDATED)
    v2 = a_version(taxonomy.id, version=2, status=VersionStatus.VALIDATED)
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(v1)
        await repos.versions.add(v2)
    taxonomy.set_active(v2, now=NOW)
    v1.deprecate(now=NOW, active_version_id=taxonomy.active_version_id)
    async with persistence.writing() as repos:
        await repos.taxonomies.save(taxonomy)
        await repos.versions.save(v1)
    async with persistence.reading() as repos:
        found = await repos.taxonomies.get(taxonomy.id)
        deprecated = await repos.versions.get(taxonomy.id, 1)
        summaries = await repos.versions.summaries(taxonomy.id)
    assert found is not None and found.active_version_id == v2.id
    assert deprecated is not None and deprecated.deprecated_at == NOW
    assert [s.deprecated_at for s in summaries] == [NOW, None]


async def test_the_same_code_under_different_parents_round_trips(
    persistence: Persistence,
) -> None:
    draft = await _stored_taxonomy(persistence)
    group = draft.add_term(id=uuid4(), code="other", parent_id=None, fields=[label("Autre")])
    category = draft.add_term(id=uuid4(), code="other", parent_id=group.id, fields=[])
    async with persistence.writing() as repos:
        await repos.versions.save(draft)
    async with persistence.writing() as repos:
        loaded = await repos.versions.get(draft.taxonomy_id, 1)
        assert loaded is not None
        a = loaded.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
        loaded.add_term(id=uuid4(), code="other", parent_id=a.id, fields=[])
        await repos.versions.save(loaded)
    async with persistence.reading() as repos:
        found = await repos.versions.get(draft.taxonomy_id, 1)
    assert found is not None
    assert found.term_at("other") == group
    assert found.term_at("other", "other") == category
    assert found.term_at("A", "other").parent_id == a.id


async def test_a_code_can_move_between_parents_in_one_save(persistence: Persistence) -> None:
    draft = await _stored_taxonomy(persistence)
    a = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    b = draft.add_term(id=uuid4(), code="B", parent_id=None, fields=[])
    x = draft.add_term(id=uuid4(), code="X", parent_id=a.id, fields=[])
    async with persistence.writing() as repos:
        await repos.versions.save(draft)
    async with persistence.writing() as repos:
        loaded = await repos.versions.get(draft.taxonomy_id, 1)
        assert loaded is not None
        loaded.edit_term(x.id, parent_id=b.id)
        loaded.add_term(id=uuid4(), code="X", parent_id=a.id, fields=[])
        await repos.versions.save(loaded)
    async with persistence.reading() as repos:
        found = await repos.versions.get(draft.taxonomy_id, 1)
    assert found is not None
    assert found.term_at("B", "X").id == x.id
    assert found.term_at("A", "X").id != x.id


async def test_a_seeded_version_round_trips_without_a_stage(persistence: Persistence) -> None:
    taxonomy = a_taxonomy(slug=unique_slug())
    root = uuid4()
    seeded = TaxonomyVersion.seeded(
        id=uuid4(),
        taxonomy_id=taxonomy.id,
        now=NOW,
        terms=(
            Term(id=root, parent_id=None, code="other", position=0, fields=(label("Autre"),)),
            Term(id=uuid4(), parent_id=root, code="other", position=0, fields=()),
        ),
    )
    async with persistence.writing() as repos:
        await repos.taxonomies.add(taxonomy)
        await repos.versions.add(seeded)
        taxonomy.set_active(seeded, now=NOW)
        await repos.taxonomies.save(taxonomy)
    async with persistence.reading() as repos:
        found = await repos.versions.get(taxonomy.id, 1)
        active = await repos.taxonomies.get(taxonomy.id)
    assert found is not None and active is not None
    assert (found.status, found.validated_at, found.validation) == (
        VersionStatus.VALIDATED,
        NOW,
        None,
    )
    assert found.terms == seeded.terms
    assert active.active_version_id == seeded.id


# Prompts


async def _stored_prompt(persistence: Persistence, **overrides: int) -> Prompt:
    prompt = a_prompt(**overrides)  # type: ignore[arg-type]
    async with persistence.writing() as repos:
        await repos.prompts.add(prompt)
    return prompt


async def test_a_prompt_round_trips_by_key(persistence: Persistence) -> None:
    prompt = await _stored_prompt(persistence, required_signatures=2)
    async with persistence.reading() as repos:
        found = await repos.prompts.get("analyzer")
        assert await repos.prompts.get("other") is None
    assert found is not None
    for field in Prompt.__slots__:
        assert getattr(found, field) == getattr(prompt, field), field


async def test_a_prompt_key_is_unique(persistence: Persistence) -> None:
    await _stored_prompt(persistence)
    with pytest.raises(PromptKeyAlreadyUsed):
        await _stored_prompt(persistence)


async def test_a_prompt_version_round_trips_with_its_exact_body(
    persistence: Persistence,
) -> None:
    prompt = await _stored_prompt(persistence)
    body = "  É {taxonomy}\r\n\tx \n"
    draft = a_prompt_version(prompt.id, body=body)
    async with persistence.writing() as repos:
        await repos.prompt_versions.add(draft)
    async with persistence.reading() as repos:
        found = await repos.prompt_versions.get(prompt.id, 1)
        by_id = await repos.prompt_versions.get_by_id(draft.id)
        assert await repos.prompt_versions.get(prompt.id, 2) is None
        assert await repos.prompt_versions.get_by_id(uuid4()) is None
        assert await repos.prompt_versions.summaries(prompt.id) == [draft.summary()]
    assert found is not None and by_id is not None
    assert found.summary() == by_id.summary() == draft.summary()
    assert found.body == body


async def test_a_prompt_body_changes_only_when_saved(persistence: Persistence) -> None:
    prompt = await _stored_prompt(persistence)
    async with persistence.writing() as repos:
        await repos.prompt_versions.add(a_prompt_version(prompt.id))
    for saved in (False, True):
        async with persistence.writing() as repos:
            draft = await repos.prompt_versions.get(prompt.id, 1)
            assert draft is not None
            draft.edit_body("New {taxonomy}")
            if saved:
                await repos.prompt_versions.save(draft)
        async with persistence.reading() as repos:
            found = await repos.prompt_versions.get(prompt.id, 1)
        assert found is not None and found.body == ("New {taxonomy}" if saved else BODY)


async def test_a_prompt_validation_and_its_signatures_round_trip(
    persistence: Persistence,
) -> None:
    prompt = await _stored_prompt(persistence, required_signatures=2)
    draft = a_prompt_version(prompt.id)
    async with persistence.writing() as repos:
        await repos.prompt_versions.add(draft)
    async with persistence.writing() as repos:
        loaded = await repos.prompt_versions.get(prompt.id, 1)
        assert loaded is not None
        loaded.submit(stage_id=uuid4(), prompt=prompt, now=NOW, author_covers=True)
        await repos.prompt_versions.save(loaded)
    async with persistence.writing() as repos:
        second = await repos.prompt_versions.get(prompt.id, 1)
        assert second is not None and second.validation == loaded.validation
        assert second.status is VersionStatus.IN_VALIDATION
        second.sign(signer_oid="s", now=LATER, covers=True, signer_display_name="S")
        await repos.prompt_versions.save(second)
    async with persistence.reading() as repos:
        final = await repos.prompt_versions.get(prompt.id, 1)
    assert final is not None and final.validation == second.validation
    assert (final.status, final.validated_at) == (VersionStatus.VALIDATED, LATER)
    assert final.validation is not None and len(final.validation.signatures) == 2


async def test_the_prompt_pointer_and_deprecation_are_saved(persistence: Persistence) -> None:
    prompt = await _stored_prompt(persistence)
    first = a_prompt_version(prompt.id, status=VersionStatus.VALIDATED)
    second = a_prompt_version(prompt.id, version=2, status=VersionStatus.VALIDATED)
    async with persistence.writing() as repos:
        await repos.prompt_versions.add(second)
        await repos.prompt_versions.add(first)
        prompt.set_active(second, now=LATER)
        await repos.prompts.save(prompt)
        first.deprecate(now=LATER, active_version_id=second.id)
        await repos.prompt_versions.save(first)
    async with persistence.reading() as repos:
        found = await repos.prompts.get("analyzer")
        summaries = await repos.prompt_versions.summaries(prompt.id)
    assert found is not None
    assert (found.active_version_id, found.updated_at) == (second.id, LATER)
    assert [(s.version, s.deprecated_at) for s in summaries] == [(1, LATER), (2, None)]


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
async def test_the_store_refuses_a_second_open_prompt_version(
    persistence: Persistence, status: VersionStatus
) -> None:
    prompt = await _stored_prompt(persistence)
    async with persistence.writing() as repos:
        await repos.prompt_versions.add(a_prompt_version(prompt.id, status=status))
    with pytest.raises(VersionAlreadyOpen):
        async with persistence.writing() as repos:
            await repos.prompt_versions.add(a_prompt_version(prompt.id, version=2))


async def test_the_store_refuses_a_duplicate_prompt_version_number(
    persistence: Persistence,
) -> None:
    prompt = await _stored_prompt(persistence)
    async with persistence.writing() as repos:
        await repos.prompt_versions.add(a_prompt_version(prompt.id, status=VersionStatus.VALIDATED))
    with pytest.raises(DuplicateVersion):
        async with persistence.writing() as repos:
            await repos.prompt_versions.add(a_prompt_version(prompt.id))


async def test_a_failed_prompt_write_leaves_nothing_behind(persistence: Persistence) -> None:
    prompt = a_prompt()
    with pytest.raises(Boom):
        async with persistence.writing() as repos:
            await repos.prompts.add(prompt)
            await repos.prompt_versions.add(a_prompt_version(prompt.id))
            raise Boom
    async with persistence.reading() as repos:
        assert await repos.prompts.get("analyzer") is None
        assert await repos.prompt_versions.summaries(prompt.id) == []
