from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import uuid4

import pytest

from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    AlreadySigned,
    AnalysisProfileSignerNotCovering,
    Invalid,
    InvalidProfileReferences,
    InvalidValue,
    SignerNotCovering,
    VersionAlreadyOpen,
    VersionNotActivatable,
    VersionNotDeprecatable,
    VersionNotEditable,
    VersionNotInValidation,
    VersionNotSubmittable,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import (
    AnalysisProfileVersion,
    profile_digest_value,
    profile_references,
)
from taxonomy.domain.model.version import VersionStatus
from tests.taxonomy.domain.analysis_profile_builders import (
    DIGEST,
    OTHER_DIGEST,
    REFERENCES,
    an_analysis_profile_stage,
    an_analysis_profile_version,
    analysis_profile,
)
from tests.taxonomy.domain.builders import AUTHOR, LATER, NOW, TEAM

OTHER_REFERENCES = replace(REFERENCES, taxonomy_version=2, prompt_key="classify-v2")


def submit(
    version: AnalysisProfileVersion,
    aggregate: AnalysisProfile,
    *,
    covers: bool = True,
    now: datetime = LATER,
    digest: str = DIGEST,
) -> None:
    version.submit(
        stage_id=uuid4(), analysis_profile=aggregate, now=now, author_covers=covers, digest=digest
    )


def a_draft(aggregate: AnalysisProfile, **overrides: Any) -> AnalysisProfileVersion:
    given: dict[str, Any] = {
        "id": uuid4(),
        "analysis_profile_id": aggregate.id,
        "now": NOW,
        "references": REFERENCES,
        "author_oid": AUTHOR,
        "author_display_name": "Author",
    }
    return AnalysisProfileVersion.first_draft(**{**given, **overrides})


# The references' shape


def test_references_are_three_slugs_and_three_version_numbers() -> None:
    references = profile_references(
        taxonomy_slug="community-feedback",
        taxonomy_version=1,
        prompt_key="classify",
        prompt_version=1,
        own_instructions_key="entities",
        own_instructions_version=1,
    )
    assert references == REFERENCES


@pytest.mark.parametrize(
    "changes",
    [
        {"taxonomy_slug": ""},
        {"taxonomy_slug": "Community Feedback"},
        {"prompt_key": "-classify"},
        {"own_instructions_key": "a" * 101},
        {"own_instructions_key": None},
        {"taxonomy_version": 0},
        {"prompt_version": -1},
        {"own_instructions_version": True},
        {"own_instructions_version": "1"},
    ],
)
def test_malformed_references_are_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(InvalidProfileReferences) as caught:
        replace(REFERENCES, **changes)
    assert isinstance(caught.value, Invalid)
    assert next(iter(changes)) in str(caught.value)


@pytest.mark.parametrize("bad", ["", "A" * 64, "a" * 63, "a" * 65, "g" * 64])
def test_a_digest_is_a_sha256_hex(bad: str) -> None:
    assert profile_digest_value(DIGEST) == DIGEST
    with pytest.raises(InvalidValue):
        profile_digest_value(bad)


# The aggregate


def test_a_profile_is_created_without_an_active_version_and_needs_one_signature() -> None:
    aggregate = analysis_profile()
    assert (aggregate.key, aggregate.name, aggregate.active_version_id) == (
        "default",
        "Default",
        None,
    )
    assert aggregate.content_owner_team_id == TEAM
    assert aggregate.required_signatures == 1


def test_a_profile_is_global() -> None:
    assert not hasattr(analysis_profile(), "countries")
    assert not hasattr(an_analysis_profile_stage(signed=False), "countries")


@pytest.mark.parametrize("key", ["", "Default", "a b", "-a", "a" * 101])
def test_a_key_is_a_slug(key: str) -> None:
    with pytest.raises(InvalidValue):
        analysis_profile(key=key)


def test_a_profile_needs_a_signature() -> None:
    with pytest.raises(InvalidValue):
        analysis_profile(required_signatures=0)


def test_a_name_is_required() -> None:
    with pytest.raises(InvalidValue):
        AnalysisProfile.create(
            id=uuid4(), key="k", name="  ", description="", content_owner_team_id=TEAM, now=NOW
        )


# Drafts


def test_the_first_draft_is_version_1_without_a_digest() -> None:
    draft = a_draft(analysis_profile(), label=" first ")
    assert (draft.version, draft.status, draft.references) == (1, VersionStatus.DRAFT, REFERENCES)
    assert (draft.label, draft.validation, draft.validated_at, draft.digest) == (
        "first",
        None,
        None,
        None,
    )
    assert (draft.author_oid, draft.author_display_name) == (AUTHOR, "Author")


def test_a_draft_may_be_opened_before_its_references_are_set() -> None:
    assert a_draft(analysis_profile(), references=None).references is None


def test_the_next_draft_copies_the_references_not_the_digest() -> None:
    aggregate = analysis_profile()
    first = an_analysis_profile_version(aggregate.id, status=VersionStatus.VALIDATED)
    third = an_analysis_profile_version(
        aggregate.id, version=3, status=VersionStatus.VALIDATED, references=OTHER_REFERENCES
    )
    draft = AnalysisProfileVersion.next_draft(
        id=uuid4(),
        analysis_profile_id=aggregate.id,
        existing=[first.summary(), third.summary()],
        now=LATER,
        copy_of=first,
        author_oid="b",
    )
    assert (draft.version, draft.references, draft.digest, draft.author_oid) == (
        4,
        REFERENCES,
        None,
        "b",
    )
    draft.set_references(OTHER_REFERENCES)
    assert first.references == REFERENCES


def test_a_next_draft_without_a_source_has_no_references() -> None:
    draft = AnalysisProfileVersion.next_draft(
        id=uuid4(), analysis_profile_id=uuid4(), existing=[], now=NOW, copy_of=None
    )
    assert (draft.version, draft.references) == (1, None)


def test_a_draft_copies_a_version_of_its_own_resource() -> None:
    with pytest.raises(InvalidValue):
        AnalysisProfileVersion.next_draft(
            id=uuid4(),
            analysis_profile_id=uuid4(),
            existing=[],
            now=NOW,
            copy_of=an_analysis_profile_version(),
        )


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_one_version_is_open_at_a_time(status: VersionStatus) -> None:
    aggregate = analysis_profile()
    with pytest.raises(VersionAlreadyOpen):
        AnalysisProfileVersion.next_draft(
            id=uuid4(),
            analysis_profile_id=aggregate.id,
            existing=[an_analysis_profile_version(aggregate.id, status=status).summary()],
            now=NOW,
            copy_of=None,
        )


# References of a version


def test_references_are_set_on_a_draft() -> None:
    draft = a_draft(analysis_profile(), references=None)
    draft.set_references(OTHER_REFERENCES)
    assert draft.references == OTHER_REFERENCES
    assert draft.summary().references == OTHER_REFERENCES


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_only_a_draft_is_edited(status: VersionStatus) -> None:
    version = an_analysis_profile_version(status=status)
    with pytest.raises(VersionNotEditable):
        version.set_references(OTHER_REFERENCES)
    assert version.references == REFERENCES


def test_a_draft_without_references_is_not_submitted() -> None:
    aggregate = analysis_profile()
    draft = a_draft(aggregate, references=None)
    with pytest.raises(InvalidProfileReferences):
        submit(draft, aggregate)
    assert (draft.status, draft.validation, draft.digest) == (VersionStatus.DRAFT, None, None)


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_no_version_past_draft_lacks_references(status: VersionStatus) -> None:
    with pytest.raises(InvalidProfileReferences):
        an_analysis_profile_version(status=status, references=None)


# Submit and sign: the digest is stored by the signature that validates


def test_the_covering_author_signs_at_submit_which_validates_with_the_digest() -> None:
    aggregate = analysis_profile()
    draft = a_draft(aggregate)
    submit(draft, aggregate)
    assert (draft.status, draft.validated_at, draft.digest) == (
        VersionStatus.VALIDATED,
        LATER,
        DIGEST,
    )
    assert draft.validation is not None
    signature = draft.validation.signatures[0]
    assert (signature.signer_oid, signature.signer_display_name) == (AUTHOR, "Author")
    assert draft.summary().digest == DIGEST


@pytest.mark.parametrize(("covers", "author"), [(False, AUTHOR), (True, None)])
def test_without_a_covering_author_the_stage_waits_without_a_digest(
    covers: bool, author: str | None
) -> None:
    aggregate = analysis_profile()
    draft = a_draft(aggregate, author_oid=author)
    submit(draft, aggregate, covers=covers)
    assert (draft.status, draft.validated_at, draft.digest) == (
        VersionStatus.IN_VALIDATION,
        None,
        None,
    )


def test_the_completing_signature_stores_its_digest() -> None:
    aggregate = analysis_profile(required_signatures=2)
    draft = a_draft(aggregate)
    submit(draft, aggregate)
    assert draft.summary().digest is None
    stage = draft.sign(signer_oid="s", now=LATER, covers=True, digest=OTHER_DIGEST)
    assert stage.is_complete
    assert (draft.status, draft.digest) == (VersionStatus.VALIDATED, OTHER_DIGEST)


@pytest.mark.parametrize("bad", ["", "nope", "A" * 64])
def test_a_malformed_digest_is_refused_and_nothing_changes(bad: str) -> None:
    aggregate = analysis_profile()
    draft = a_draft(aggregate)
    with pytest.raises(InvalidValue):
        submit(draft, aggregate, digest=bad)
    assert (draft.status, draft.validation) == (VersionStatus.DRAFT, None)
    pending = an_analysis_profile_version(status=VersionStatus.IN_VALIDATION)
    with pytest.raises(InvalidValue):
        pending.sign(signer_oid="s", now=LATER, covers=True, digest=bad)
    assert pending.status is VersionStatus.IN_VALIDATION
    assert pending.validation is not None and pending.validation.signatures == ()


def test_the_stage_is_a_snapshot_and_a_user_signs_once() -> None:
    aggregate = analysis_profile(required_signatures=2)
    draft = a_draft(aggregate)
    submit(draft, aggregate)
    with pytest.raises(AlreadySigned):
        draft.sign(signer_oid=AUTHOR, now=LATER, covers=True, digest=DIGEST)
    draft.sign(signer_oid="s", now=LATER, covers=True, digest=DIGEST)
    assert draft.is_validated


def test_a_signer_covers_the_stage() -> None:
    version = an_analysis_profile_version(status=VersionStatus.IN_VALIDATION)
    with pytest.raises(AnalysisProfileSignerNotCovering) as caught:
        version.sign(signer_oid="s", now=LATER, covers=False, digest=DIGEST)
    assert isinstance(caught.value, SignerNotCovering)
    assert version.status is VersionStatus.IN_VALIDATION


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_only_a_draft_is_submitted(status: VersionStatus) -> None:
    aggregate = analysis_profile()
    with pytest.raises(VersionNotSubmittable):
        submit(an_analysis_profile_version(aggregate.id, status=status), aggregate)


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.VALIDATED])
def test_only_a_version_in_validation_is_signed(status: VersionStatus) -> None:
    with pytest.raises(VersionNotInValidation):
        an_analysis_profile_version(status=status).sign(
            signer_oid="s", now=LATER, covers=True, digest=DIGEST
        )


def test_a_version_is_submitted_with_its_own_resource() -> None:
    with pytest.raises(InvalidValue):
        submit(an_analysis_profile_version(), analysis_profile())


# Active and deprecated


def test_activate_roll_back_and_clear() -> None:
    aggregate = analysis_profile()
    first = an_analysis_profile_version(aggregate.id, status=VersionStatus.VALIDATED)
    second = an_analysis_profile_version(aggregate.id, version=2, status=VersionStatus.VALIDATED)
    for target in (first, second, first, None):
        aggregate.set_active(target, now=LATER)
        assert aggregate.active_version_id == (target.id if target is not None else None)
    assert aggregate.updated_at == LATER


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_only_a_validated_version_is_activated_or_deprecated(status: VersionStatus) -> None:
    aggregate = analysis_profile()
    version = an_analysis_profile_version(aggregate.id, status=status)
    with pytest.raises(VersionNotActivatable):
        aggregate.set_active(version, now=LATER)
    with pytest.raises(VersionNotDeprecatable):
        version.deprecate(now=LATER, active_version_id=None)


def test_a_profile_activates_its_own_versions() -> None:
    with pytest.raises(InvalidValue):
        analysis_profile().set_active(
            an_analysis_profile_version(status=VersionStatus.VALIDATED), now=LATER
        )


def test_a_deprecated_version_stays_deprecated_and_is_not_activated() -> None:
    aggregate = analysis_profile()
    version = an_analysis_profile_version(aggregate.id, status=VersionStatus.VALIDATED)
    version.deprecate(now=NOW, active_version_id=None)
    version.deprecate(now=LATER, active_version_id=None)
    assert version.deprecated_at == NOW and version.is_deprecated
    with pytest.raises(VersionNotActivatable):
        aggregate.set_active(version, now=LATER)


def test_the_active_version_is_not_deprecated() -> None:
    version = an_analysis_profile_version(status=VersionStatus.VALIDATED)
    with pytest.raises(ActiveVersionDeprecation):
        version.deprecate(now=LATER, active_version_id=version.id)


# Consistency of a loaded version


@pytest.mark.parametrize(
    "changes",
    [
        {"version": 0},
        {"validated_at": LATER},
        {"digest": DIGEST},
        {"deprecated_at": LATER},
        {"validation": an_analysis_profile_stage(signed=False)},
        {"status": VersionStatus.IN_VALIDATION},
        {
            "status": VersionStatus.IN_VALIDATION,
            "validation": an_analysis_profile_stage(signed=False),
            "digest": DIGEST,
        },
        {
            "status": VersionStatus.VALIDATED,
            "validated_at": LATER,
            "validation": an_analysis_profile_stage(signed=True),
        },
        {
            "status": VersionStatus.VALIDATED,
            "validated_at": LATER,
            "validation": an_analysis_profile_stage(signed=True),
            "digest": "not hex",
        },
        {
            "status": VersionStatus.VALIDATED,
            "validated_at": LATER,
            "validation": an_analysis_profile_stage(signed=False),
            "digest": DIGEST,
        },
    ],
)
def test_an_inconsistent_version_is_refused(changes: dict[str, Any]) -> None:
    given: dict[str, Any] = {
        "id": uuid4(),
        "analysis_profile_id": uuid4(),
        "version": 1,
        "label": None,
        "status": VersionStatus.DRAFT,
        "references": REFERENCES,
        "created_at": NOW,
        "validated_at": None,
    }
    with pytest.raises(InvalidValue):
        AnalysisProfileVersion(**{**given, **changes})


def test_a_validated_version_loads_with_its_digest() -> None:
    version = an_analysis_profile_version(status=VersionStatus.VALIDATED)
    assert (version.digest, version.references) == (DIGEST, REFERENCES)
