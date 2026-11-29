from uuid import uuid4

import pytest

from taxonomy.domain.errors import (
    DuplicateTermCode,
    InvalidParent,
    InvalidValue,
    TermCodeImmutable,
    TermNotFound,
    VersionAlreadyOpen,
    VersionNotEditable,
    VersionNotInValidation,
)
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term, VersionStatus
from tests.taxonomy.domain.builders import LATER, NOW, a_taxonomy, a_version, label

# Numbering and the single open version


def test_the_first_draft_is_version_1() -> None:
    taxonomy_id = uuid4()
    draft = TaxonomyVersion.first_draft(id=uuid4(), taxonomy_id=taxonomy_id, now=NOW)
    assert (draft.taxonomy_id, draft.version, draft.status) == (taxonomy_id, 1, VersionStatus.DRAFT)
    assert draft.terms == ()
    assert draft.validated_at is None
    assert draft.is_open and draft.is_editable


def test_a_new_draft_follows_the_highest_version() -> None:
    taxonomy_id = uuid4()
    existing = [
        a_version(taxonomy_id, version=1, status=VersionStatus.VALIDATED).summary(),
        a_version(taxonomy_id, version=2, status=VersionStatus.VALIDATED).summary(),
    ]
    draft = TaxonomyVersion.next_draft(
        id=uuid4(), taxonomy_id=taxonomy_id, existing=existing, now=LATER, label="2027"
    )
    assert (draft.version, draft.label, draft.created_at) == (3, "2027", LATER)


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_no_new_draft_while_a_version_is_open(status: VersionStatus) -> None:
    taxonomy_id = uuid4()
    existing = [
        a_version(taxonomy_id, version=1, status=VersionStatus.VALIDATED).summary(),
        a_version(taxonomy_id, version=2, status=status).summary(),
    ]
    with pytest.raises(VersionAlreadyOpen) as refused:
        TaxonomyVersion.next_draft(id=uuid4(), taxonomy_id=taxonomy_id, existing=existing, now=NOW)
    assert (refused.value.version, refused.value.status) == (2, status.value)
    assert "version 2 is already open" in str(refused.value)
    with pytest.raises(VersionAlreadyOpen):
        TaxonomyVersion.ensure_none_open(existing)


def test_a_draft_after_none_is_version_1() -> None:
    draft = TaxonomyVersion.next_draft(id=uuid4(), taxonomy_id=uuid4(), existing=[], now=NOW)
    assert draft.version == 1


def test_a_new_draft_can_copy_another_versions_tree_with_new_ids() -> None:
    taxonomy_id = uuid4()
    source = a_version(taxonomy_id, status=VersionStatus.VALIDATED)
    source = _with_terms(source)
    draft = TaxonomyVersion.next_draft(
        id=uuid4(),
        taxonomy_id=taxonomy_id,
        existing=[source.summary()],
        now=NOW,
        copy_of=source,
    )
    assert draft.version == 2
    assert {t.code for t in draft.terms} == {"A", "A1", "B"}
    assert not {t.id for t in draft.terms} & {t.id for t in source.terms}
    a1 = draft.term_at("A", "A1")
    assert a1.parent_id == draft.term_at("A").id
    assert a1.fields == source.term_at("A", "A1").fields


def test_copying_from_another_taxonomy_is_refused() -> None:
    with pytest.raises(InvalidValue):
        TaxonomyVersion.next_draft(
            id=uuid4(), taxonomy_id=uuid4(), existing=[], now=NOW, copy_of=a_version()
        )


def test_version_numbers_start_at_1() -> None:
    with pytest.raises(InvalidValue):
        a_version(version=0)


def test_validated_at_goes_with_the_validated_status() -> None:
    with pytest.raises(InvalidValue):
        TaxonomyVersion(
            id=uuid4(),
            taxonomy_id=uuid4(),
            version=1,
            label=None,
            status=VersionStatus.VALIDATED,
            created_at=NOW,
            validated_at=None,
        )
    with pytest.raises(InvalidValue):
        TaxonomyVersion(
            id=uuid4(),
            taxonomy_id=uuid4(),
            version=1,
            label=None,
            status=VersionStatus.DRAFT,
            created_at=NOW,
            validated_at=LATER,
        )


# Editing


def _with_terms(version: TaxonomyVersion) -> TaxonomyVersion:
    a, a1, b = uuid4(), uuid4(), uuid4()
    return TaxonomyVersion(
        id=version.id,
        taxonomy_id=version.taxonomy_id,
        version=version.version,
        label=version.label,
        status=version.status,
        created_at=version.created_at,
        validated_at=version.validated_at,
        author_oid=version.author_oid,
        validation=version.validation,
        terms=(
            Term(id=a, parent_id=None, code="A", position=0, fields=(label("Alpha"),)),
            Term(id=a1, parent_id=a, code="A1", position=0, fields=(label("Alpha un"),)),
            Term(id=b, parent_id=None, code="B", position=1, fields=()),
        ),
    )


def test_terms_are_added_to_a_draft_as_a_tree() -> None:
    draft = a_version()
    root = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[label("Alpha")])
    child = draft.add_term(id=uuid4(), code="A1", parent_id=root.id, fields=[])
    second = draft.add_term(id=uuid4(), code="B", parent_id=None, fields=[])
    assert (root.position, second.position, child.position) == (0, 1, 0)
    assert draft.children_of(None) == (root, second)
    assert draft.children_of(root.id) == (child,)


def test_an_explicit_position_orders_siblings() -> None:
    draft = a_version()
    late = draft.add_term(id=uuid4(), code="Z", parent_id=None, position=5, fields=[])
    early = draft.add_term(id=uuid4(), code="Y", parent_id=None, position=1, fields=[])
    assert draft.children_of(None) == (early, late)


def test_two_root_terms_cannot_share_a_code() -> None:
    draft = a_version()
    draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    with pytest.raises(DuplicateTermCode):
        draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])


def test_siblings_cannot_share_a_code() -> None:
    draft = a_version()
    root = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    draft.add_term(id=uuid4(), code="X", parent_id=root.id, fields=[])
    with pytest.raises(DuplicateTermCode):
        draft.add_term(id=uuid4(), code="X", parent_id=root.id, fields=[])


def test_terms_under_different_parents_can_share_a_code() -> None:
    draft = a_version()
    other = draft.add_term(id=uuid4(), code="other", parent_id=None, fields=[])
    nested = draft.add_term(id=uuid4(), code="other", parent_id=other.id, fields=[])
    a = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    beside = draft.add_term(id=uuid4(), code="other", parent_id=a.id, fields=[])
    assert [t.code for t in draft.terms] == ["other", "other", "A", "other"]
    assert draft.term_at("other") == other
    assert draft.term_at("other", "other") == nested
    assert draft.term_at("A", "other") == beside


def test_a_term_cannot_move_beside_a_sibling_with_its_code() -> None:
    draft = a_version()
    a = draft.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    b = draft.add_term(id=uuid4(), code="B", parent_id=None, fields=[])
    draft.add_term(id=uuid4(), code="X", parent_id=a.id, fields=[])
    x_under_b = draft.add_term(id=uuid4(), code="X", parent_id=b.id, fields=[])
    with pytest.raises(DuplicateTermCode):
        draft.edit_term(x_under_b.id, parent_id=a.id)
    assert draft.term(x_under_b.id).parent_id == b.id
    moved = draft.edit_term(x_under_b.id, parent_id=None)
    assert (moved.parent_id, moved.code) == (None, "X")


def test_a_term_is_found_by_its_path_of_codes() -> None:
    draft = _with_terms(a_version())
    assert draft.term_at("A", "A1").code == "A1"
    with pytest.raises(TermNotFound):
        draft.term_at("A1")
    with pytest.raises(TermNotFound):
        draft.term_at("B", "A1")
    with pytest.raises(InvalidValue):
        draft.term_at()


def test_the_same_code_may_exist_in_another_version() -> None:
    first, second = a_version(), a_version()
    first.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    second.add_term(id=uuid4(), code="A", parent_id=None, fields=[])


def test_a_constructed_version_with_duplicate_codes_is_rejected() -> None:
    with pytest.raises(DuplicateTermCode):
        a_version(
            terms=(
                Term(id=uuid4(), parent_id=None, code="A", position=0, fields=()),
                Term(id=uuid4(), parent_id=None, code="A", position=1, fields=()),
            )
        )


def test_a_constructed_version_with_duplicate_sibling_codes_is_rejected() -> None:
    root = uuid4()
    with pytest.raises(DuplicateTermCode):
        a_version(
            terms=(
                Term(id=root, parent_id=None, code="A", position=0, fields=()),
                Term(id=uuid4(), parent_id=root, code="X", position=0, fields=()),
                Term(id=uuid4(), parent_id=root, code="X", position=1, fields=()),
            )
        )


def test_a_constructed_version_may_share_codes_across_parents() -> None:
    root = uuid4()
    version = a_version(
        terms=(
            Term(id=root, parent_id=None, code="other", position=0, fields=()),
            Term(id=uuid4(), parent_id=root, code="other", position=0, fields=()),
        )
    )
    assert version.term_at("other", "other").parent_id == root


def test_a_parent_must_be_a_term_of_the_version() -> None:
    draft = a_version()
    with pytest.raises(InvalidParent):
        draft.add_term(id=uuid4(), code="A", parent_id=uuid4(), fields=[])
    with pytest.raises(InvalidParent):
        a_version(terms=(Term(id=uuid4(), parent_id=uuid4(), code="A", position=0, fields=()),))


@pytest.mark.parametrize("code", ["", "   "])
def test_a_code_is_required(code: str) -> None:
    with pytest.raises(InvalidValue):
        a_version().add_term(id=uuid4(), code=code, parent_id=None, fields=[])


def test_a_position_is_not_negative() -> None:
    with pytest.raises(InvalidValue):
        a_version().add_term(id=uuid4(), code="A", parent_id=None, position=-1, fields=[])


def test_a_term_is_edited_in_place() -> None:
    draft = _with_terms(a_version())
    a1 = draft.term_at("A", "A1")
    b = draft.term_at("B")
    fields = [label("Beta un"), Field(key="definition", lang=None, value="Def")]
    edited = draft.edit_term(a1.id, parent_id=b.id, fields=fields)
    assert (edited.id, edited.code, edited.parent_id, edited.position) == (a1.id, "A1", b.id, 0)
    assert edited.fields == tuple(fields)
    assert draft.children_of(b.id) == (edited,)
    moved = draft.edit_term(a1.id, parent_id=None, position=7)
    assert (moved.parent_id, moved.position, moved.code) == (None, 7, "A1")


def test_a_term_accepts_its_own_code_in_an_edit() -> None:
    draft = _with_terms(a_version())
    a = draft.term_at("A")
    assert draft.edit_term(a.id, code="A", position=4).code == "A"


def test_a_terms_code_is_immutable() -> None:
    draft = _with_terms(a_version())
    a = draft.term_at("A")
    with pytest.raises(TermCodeImmutable) as refused:
        draft.edit_term(a.id, code="A0", position=4)
    assert "immutable" in str(refused.value)
    assert draft.term(a.id) == a


def test_a_term_cannot_become_its_own_ancestor() -> None:
    draft = _with_terms(a_version())
    a, a1 = draft.term_at("A"), draft.term_at("A", "A1")
    with pytest.raises(InvalidParent):
        draft.edit_term(a.id, parent_id=a.id)
    with pytest.raises(InvalidParent):
        draft.edit_term(a.id, parent_id=a1.id)


def test_removing_a_term_removes_its_subtree() -> None:
    draft = _with_terms(a_version())
    a = draft.term_at("A")
    removed = draft.remove_term(a.id)
    assert len(removed) == 2
    assert [t.code for t in draft.terms] == ["B"]


def test_unknown_terms_are_not_found() -> None:
    draft = a_version()
    with pytest.raises(TermNotFound):
        draft.edit_term(uuid4(), fields=[])
    with pytest.raises(TermNotFound):
        draft.remove_term(uuid4())


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_a_non_draft_version_rejects_every_edit(status: VersionStatus) -> None:
    version = _with_terms(a_version(status=status))
    a = version.term_at("A")
    before = version.terms
    with pytest.raises(VersionNotEditable):
        version.add_term(id=uuid4(), code="C", parent_id=None, fields=[])
    with pytest.raises(VersionNotEditable):
        version.edit_term(a.id, fields=[])
    with pytest.raises(VersionNotEditable):
        version.remove_term(a.id)
    assert version.terms == before
    assert not version.is_editable


def test_open_means_draft_or_in_validation() -> None:
    assert a_version(status=VersionStatus.IN_VALIDATION).is_open
    assert not a_version(status=VersionStatus.VALIDATED).is_open


def test_terms_are_listed_depth_first_in_sibling_order() -> None:
    draft = _with_terms(a_version())
    assert [t.code for t in draft.terms] == ["A", "A1", "B"]


# Seeded: validated outside the signature flow


def test_a_seeded_version_is_version_1_validated_without_a_stage() -> None:
    taxonomy_id, root = uuid4(), uuid4()
    terms = (
        Term(id=root, parent_id=None, code="other", position=0, fields=(label("Autre"),)),
        Term(id=uuid4(), parent_id=root, code="other", position=0, fields=()),
    )
    seeded = TaxonomyVersion.seeded(
        id=uuid4(), taxonomy_id=taxonomy_id, now=NOW, terms=terms, label="Source v2"
    )
    assert (seeded.version, seeded.status, seeded.validated_at) == (
        1,
        VersionStatus.VALIDATED,
        NOW,
    )
    assert seeded.validation is None
    assert seeded.author_oid is None
    assert seeded.label == "Source v2"
    assert seeded.created_at == NOW
    assert seeded.terms == terms
    assert not seeded.is_open and not seeded.is_editable


def test_a_seeded_version_rejects_edits_and_signatures() -> None:
    seeded = TaxonomyVersion.seeded(id=uuid4(), taxonomy_id=uuid4(), now=NOW, terms=())
    with pytest.raises(VersionNotEditable):
        seeded.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    with pytest.raises(VersionNotInValidation):
        seeded.sign(signer_oid="someone", now=LATER, covers=True)


def test_a_seeded_version_can_become_active() -> None:
    taxonomy = a_taxonomy()
    seeded = TaxonomyVersion.seeded(id=uuid4(), taxonomy_id=taxonomy.id, now=NOW, terms=())
    taxonomy.set_active(seeded, now=LATER)
    assert taxonomy.active_version_id == seeded.id


def test_only_a_validated_version_may_have_no_stage() -> None:
    with pytest.raises(InvalidValue):
        TaxonomyVersion(
            id=uuid4(),
            taxonomy_id=uuid4(),
            version=1,
            label=None,
            status=VersionStatus.IN_VALIDATION,
            created_at=NOW,
            validated_at=None,
        )
    stageless = TaxonomyVersion(
        id=uuid4(),
        taxonomy_id=uuid4(),
        version=1,
        label=None,
        status=VersionStatus.VALIDATED,
        created_at=NOW,
        validated_at=NOW,
    )
    assert stageless.is_validated and stageless.validation is None
