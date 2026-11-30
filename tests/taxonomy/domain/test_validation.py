from uuid import uuid4

import pytest

from taxonomy.domain.errors import (
    AlreadySigned,
    InvalidValue,
    SignerNotCovering,
    VersionNotEditable,
    VersionNotInValidation,
    VersionNotSubmittable,
)
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.validation import CONTENT_OWNER, Signature, ValidationStage
from taxonomy.domain.model.version import TaxonomyVersion, VersionStatus
from tests.taxonomy.domain.builders import (
    AUTHOR,
    LATER,
    NOW,
    TEAM,
    a_stage,
    a_taxonomy,
    a_version,
)


def _draft(
    required: int = 1, countries: frozenset[str] = frozenset({"ML", "CI"})
) -> tuple[Taxonomy, TaxonomyVersion]:
    taxonomy = a_taxonomy(countries=countries, required_signatures=required)
    draft = TaxonomyVersion.first_draft(
        id=uuid4(), taxonomy_id=taxonomy.id, now=NOW, author_oid=AUTHOR
    )
    return taxonomy, draft


def test_a_draft_records_its_author() -> None:
    _, draft = _draft()
    assert draft.author_oid == AUTHOR
    following = TaxonomyVersion.next_draft(
        id=uuid4(), taxonomy_id=uuid4(), existing=[], now=NOW, author_oid="other"
    )
    assert following.author_oid == "other"


def test_submitting_opens_a_content_owner_stage_with_a_snapshot() -> None:
    taxonomy, draft = _draft(required=2)
    stage = draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=LATER, author_covers=False)
    assert draft.status is VersionStatus.IN_VALIDATION
    assert draft.validation == stage
    assert stage.role == CONTENT_OWNER
    assert (stage.team_id, stage.countries, stage.required_signatures) == (
        TEAM,
        frozenset({"ML", "CI"}),
        2,
    )
    assert (stage.opened_at, stage.signatures) == (LATER, ())
    assert draft.validated_at is None


def test_the_snapshot_does_not_follow_later_taxonomy_changes() -> None:
    taxonomy, draft = _draft()
    stage = draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=NOW, author_covers=False)
    taxonomy.content_owner_team_id = uuid4()
    taxonomy.countries = frozenset({"SN"})
    assert draft.validation is stage
    assert (stage.team_id, stage.countries) == (TEAM, frozenset({"ML", "CI"}))


def test_the_author_auto_signs_when_covering() -> None:
    taxonomy, draft = _draft(required=2)
    stage = draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=LATER, author_covers=True)
    assert stage.signatures == (Signature(AUTHOR, LATER),)
    assert draft.status is VersionStatus.IN_VALIDATION


def test_the_author_signature_takes_the_name_recorded_when_the_draft_opened() -> None:
    taxonomy = a_taxonomy(required_signatures=2)
    draft = TaxonomyVersion.first_draft(
        id=uuid4(),
        taxonomy_id=taxonomy.id,
        now=NOW,
        author_oid=AUTHOR,
        author_display_name="  Ada Author ",
    )
    assert draft.author_display_name == "Ada Author"
    assert draft.summary().author_display_name == "Ada Author"
    stage = draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=LATER, author_covers=True)
    assert stage.signatures == (Signature(AUTHOR, LATER, "Ada Author"),)


def test_a_draft_without_an_author_name_has_none() -> None:
    _, draft = _draft()
    assert draft.author_display_name is None
    following = TaxonomyVersion.next_draft(
        id=uuid4(),
        taxonomy_id=uuid4(),
        existing=[],
        now=NOW,
        author_oid="o",
        author_display_name=" ",
    )
    assert following.author_display_name is None


def test_a_signature_without_a_name_has_none() -> None:
    assert Signature("someone", NOW).signer_display_name is None
    assert Signature("someone", NOW, "   ").signer_display_name is None


def test_the_author_does_not_sign_when_not_covering() -> None:
    taxonomy, draft = _draft(required=1)
    stage = draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=LATER, author_covers=False)
    assert stage.signatures == ()
    assert draft.status is VersionStatus.IN_VALIDATION


def test_a_covering_author_alone_validates_a_one_signature_stage() -> None:
    taxonomy, draft = _draft(required=1)
    draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=LATER, author_covers=True)
    assert draft.status is VersionStatus.VALIDATED
    assert draft.validated_at == LATER


def test_only_a_draft_can_be_submitted() -> None:
    taxonomy = a_taxonomy()
    for status in (VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED):
        version = a_version(taxonomy.id, status=status)
        with pytest.raises(VersionNotSubmittable):
            version.submit(stage_id=uuid4(), taxonomy=taxonomy, now=NOW, author_covers=True)


def test_a_version_is_submitted_with_its_own_taxonomy() -> None:
    _, draft = _draft()
    with pytest.raises(InvalidValue):
        draft.submit(stage_id=uuid4(), taxonomy=a_taxonomy(), now=NOW, author_covers=False)


# Signing


def _submitted(required: int) -> TaxonomyVersion:
    taxonomy, draft = _draft(required=required)
    draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=NOW, author_covers=False)
    return draft


def test_a_signature_keeps_the_signer_name() -> None:
    version = _submitted(required=2)
    stage = version.sign(signer_oid="alice", now=LATER, covers=True, signer_display_name="Alice")
    assert stage.signatures == (Signature("alice", LATER, "Alice"),)


def test_a_covering_signature_counts() -> None:
    version = _submitted(required=2)
    version.sign(signer_oid="alice", now=LATER, covers=True)
    assert version.validation is not None
    assert version.validation.signatures == (Signature("alice", LATER),)
    assert version.status is VersionStatus.IN_VALIDATION


def test_reaching_the_required_signatures_validates_the_version() -> None:
    version = _submitted(required=2)
    version.sign(signer_oid="alice", now=NOW, covers=True)
    version.sign(signer_oid="bob", now=LATER, covers=True)
    assert version.status is VersionStatus.VALIDATED
    assert version.validated_at == LATER
    with pytest.raises(VersionNotEditable):
        version.add_term(id=uuid4(), code="A", parent_id=None, fields=[])
    with pytest.raises(VersionNotInValidation):
        version.sign(signer_oid="carol", now=LATER, covers=True)


def test_a_non_covering_signer_is_refused() -> None:
    version = _submitted(required=1)
    with pytest.raises(SignerNotCovering):
        version.sign(signer_oid="mallory", now=NOW, covers=False)
    assert version.validation is not None and version.validation.signatures == ()


def test_a_user_signs_at_most_once() -> None:
    version = _submitted(required=2)
    version.sign(signer_oid="alice", now=NOW, covers=True)
    with pytest.raises(AlreadySigned):
        version.sign(signer_oid="alice", now=LATER, covers=True)


def test_the_author_cannot_sign_again_after_auto_signing() -> None:
    taxonomy, draft = _draft(required=2)
    draft.submit(stage_id=uuid4(), taxonomy=taxonomy, now=NOW, author_covers=True)
    with pytest.raises(AlreadySigned):
        draft.sign(signer_oid=AUTHOR, now=LATER, covers=True)


def test_only_a_version_in_validation_is_signed_and_that_is_checked_first() -> None:
    _, draft = _draft()
    with pytest.raises(VersionNotInValidation):
        draft.sign(signer_oid="alice", now=NOW, covers=True)
    with pytest.raises(VersionNotInValidation):
        draft.sign(signer_oid="mallory", now=NOW, covers=False)


# Consistency of stored versions


def test_a_stage_goes_with_a_non_draft_status() -> None:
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
    with pytest.raises(InvalidValue):
        TaxonomyVersion(
            id=uuid4(),
            taxonomy_id=uuid4(),
            version=1,
            label=None,
            status=VersionStatus.DRAFT,
            created_at=NOW,
            validated_at=None,
            validation=a_stage(signed=False),
        )


def test_validated_means_enough_signatures() -> None:
    with pytest.raises(InvalidValue):
        TaxonomyVersion(
            id=uuid4(),
            taxonomy_id=uuid4(),
            version=1,
            label=None,
            status=VersionStatus.VALIDATED,
            created_at=NOW,
            validated_at=LATER,
            validation=a_stage(signed=False),
        )
    with pytest.raises(InvalidValue):
        TaxonomyVersion(
            id=uuid4(),
            taxonomy_id=uuid4(),
            version=1,
            label=None,
            status=VersionStatus.IN_VALIDATION,
            created_at=NOW,
            validated_at=None,
            validation=a_stage(signed=True),
        )


def test_a_stage_rejects_bad_snapshots() -> None:
    def stage(**overrides: object) -> ValidationStage:
        values: dict[str, object] = {
            "id": uuid4(),
            "role": CONTENT_OWNER,
            "team_id": TEAM,
            "countries": frozenset({"ml"}),
            "required_signatures": 1,
            "opened_at": NOW,
        }
        values.update(overrides)
        return ValidationStage(**values)  # type: ignore[arg-type]

    assert stage().countries == frozenset({"ML"})
    for bad in (
        {"role": "steward"},
        {"required_signatures": 0},
        {"signatures": (Signature("a", NOW), Signature("a", LATER))},
    ):
        with pytest.raises(InvalidValue):
            stage(**bad)
    with pytest.raises(InvalidValue):
        Signature(" ", NOW)


def test_the_status_cannot_be_assigned_from_outside() -> None:
    version = a_version()
    with pytest.raises(AttributeError):
        version.status = VersionStatus.VALIDATED  # type: ignore[misc]
