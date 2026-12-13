from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import uuid4

import pytest

from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    AlreadySigned,
    Invalid,
    InvalidOwnInstructionsBody,
    InvalidValue,
    OwnInstructionsSignerNotCovering,
    SignerNotCovering,
    VersionAlreadyOpen,
    VersionNotActivatable,
    VersionNotDeprecatable,
    VersionNotEditable,
    VersionNotInValidation,
    VersionNotSubmittable,
)
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import (
    OwnInstructionsVersion,
    own_instructions_body,
)
from taxonomy.domain.model.version import VersionStatus
from tests.taxonomy.domain.builders import AUTHOR, LATER, NOW, TEAM
from tests.taxonomy.domain.own_instructions_builders import (
    BODY,
    an_own_instructions_stage,
    an_own_instructions_version,
    own_instructions,
)

OTHER_BODY = "cough: toux\n"
VALID_BODIES = [
    "malaria: palu",
    "malaria: palu; paludisme",
    "malaria:palu;paludisme",
    "  malaria  :  palu ;  paludisme  ",
    "malaria: palu\n\n\nfever: fièvre\n",
    "\n  \nmalaria: palu\r\nfever: fièvre\r\n",
    "malaria: palu;",
    "malaria: ; palu",
    "time: 10:30; noon",
    "Malaria: palu\nmalaria: paludisme",
]
INVALID_BODIES = [
    "",
    "  \n",
    "\n\t\n",
    "malaria",
    "malaria palu; paludisme",
    ": palu",
    "   : palu",
    "malaria:",
    "malaria:   ",
    "malaria: ;",
    "malaria: ; ;  ",
    "malaria: palu\nfever",
    "malaria: palu\nmalaria: paludisme",
    "malaria: palu\n  malaria  : paludisme",
]


def submit(
    version: OwnInstructionsVersion,
    aggregate: OwnInstructions,
    *,
    covers: bool = True,
    now: datetime = LATER,
) -> None:
    version.submit(stage_id=uuid4(), own_instructions=aggregate, now=now, author_covers=covers)


def a_draft(aggregate: OwnInstructions, **overrides: Any) -> OwnInstructionsVersion:
    given: dict[str, Any] = {
        "id": uuid4(),
        "own_instructions_id": aggregate.id,
        "now": NOW,
        "body": BODY,
        "author_oid": AUTHOR,
        "author_display_name": "Author",
    }
    return OwnInstructionsVersion.first_draft(**{**given, **overrides})


# The body validator


@pytest.mark.parametrize("body", VALID_BODIES)
def test_a_valid_body_is_returned_exactly_as_given(body: str) -> None:
    assert own_instructions_body(body) == body


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_an_invalid_body_is_an_invalid_value(body: str) -> None:
    with pytest.raises(InvalidOwnInstructionsBody) as caught:
        own_instructions_body(body)
    assert isinstance(caught.value, InvalidValue) and isinstance(caught.value, Invalid)


def test_a_refusal_names_the_line() -> None:
    with pytest.raises(InvalidOwnInstructionsBody, match="line 3"):
        own_instructions_body("malaria: palu\n\nfever\n")


def test_a_duplicate_label_names_both_lines() -> None:
    with pytest.raises(InvalidOwnInstructionsBody, match=r"'malaria'.*line 4.*line 1"):
        own_instructions_body("malaria: palu\nfever: fièvre\n\n malaria : paludisme")


# The aggregate


def test_own_instructions_are_created_without_an_active_version_and_need_one_signature() -> None:
    aggregate = own_instructions()
    assert (aggregate.key, aggregate.name, aggregate.active_version_id) == (
        "entities",
        "Entities",
        None,
    )
    assert aggregate.content_owner_team_id == TEAM
    assert aggregate.required_signatures == 1


def test_own_instructions_are_global() -> None:
    assert not hasattr(own_instructions(), "countries")
    assert not hasattr(an_own_instructions_stage(signed=False), "countries")
    assert not hasattr(an_own_instructions_version(), "terms")


@pytest.mark.parametrize("key", ["", "Entities", "a b", "-a", "a" * 101])
def test_a_key_is_a_slug(key: str) -> None:
    with pytest.raises(InvalidValue):
        own_instructions(key=key)


def test_own_instructions_need_a_signature() -> None:
    with pytest.raises(InvalidValue):
        own_instructions(required_signatures=0)


def test_a_name_is_required_and_text_is_trimmed() -> None:
    with pytest.raises(InvalidValue):
        OwnInstructions.create(
            id=uuid4(),
            key="k",
            name="  ",
            description="",
            content_owner_team_id=TEAM,
            now=NOW,
        )


# Drafts


def test_the_first_draft_is_version_1() -> None:
    draft = a_draft(own_instructions(), label=" first ")
    assert (draft.version, draft.status, draft.body) == (1, VersionStatus.DRAFT, BODY)
    assert (draft.label, draft.validation, draft.validated_at) == ("first", None, None)
    assert (draft.author_oid, draft.author_display_name) == (AUTHOR, "Author")


def test_a_draft_may_be_opened_before_its_body_is_written() -> None:
    assert a_draft(own_instructions(), body=None).body == ""


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_a_given_first_body_is_validated(body: str) -> None:
    with pytest.raises(InvalidOwnInstructionsBody):
        a_draft(own_instructions(), body=body)


def test_the_next_draft_copies_the_body_under_the_next_number() -> None:
    aggregate = own_instructions()
    first = an_own_instructions_version(aggregate.id, status=VersionStatus.VALIDATED)
    third = an_own_instructions_version(
        aggregate.id, version=3, status=VersionStatus.VALIDATED, body=OTHER_BODY
    )
    draft = OwnInstructionsVersion.next_draft(
        id=uuid4(),
        own_instructions_id=aggregate.id,
        existing=[first.summary(), third.summary()],
        now=LATER,
        copy_of=first,
        author_oid="b",
    )
    assert (draft.version, draft.body, draft.author_oid) == (4, BODY, "b")
    draft.edit_body(OTHER_BODY)
    assert first.body == BODY


def test_a_next_draft_without_a_source_has_an_empty_body() -> None:
    draft = OwnInstructionsVersion.next_draft(
        id=uuid4(), own_instructions_id=uuid4(), existing=[], now=NOW, copy_of=None
    )
    assert (draft.version, draft.body) == (1, "")


def test_a_draft_copies_a_version_of_its_own_resource() -> None:
    with pytest.raises(InvalidValue):
        OwnInstructionsVersion.next_draft(
            id=uuid4(),
            own_instructions_id=uuid4(),
            existing=[],
            now=NOW,
            copy_of=an_own_instructions_version(),
        )


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_one_version_is_open_at_a_time(status: VersionStatus) -> None:
    aggregate = own_instructions()
    with pytest.raises(VersionAlreadyOpen) as caught:
        OwnInstructionsVersion.next_draft(
            id=uuid4(),
            own_instructions_id=aggregate.id,
            existing=[an_own_instructions_version(aggregate.id, status=status).summary()],
            now=NOW,
            copy_of=None,
        )
    assert (caught.value.version, caught.value.status) == (1, status.value)


# The body of a version


def test_a_body_is_kept_exactly_as_given() -> None:
    draft = an_own_instructions_version()
    draft.edit_body("  fièvre : chaud ;  corps\r\n\n")
    assert draft.body == "  fièvre : chaud ;  corps\r\n\n"


@pytest.mark.parametrize("body", VALID_BODIES)
def test_a_valid_body_is_edited_and_validated(body: str) -> None:
    aggregate = own_instructions()
    assert a_draft(aggregate, body=body).body == body
    draft = a_draft(aggregate)
    draft.edit_body(body)
    submit(draft, aggregate)
    assert (draft.status, draft.body) == (VersionStatus.VALIDATED, body)


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_an_invalid_body_is_refused_and_the_draft_unchanged(body: str) -> None:
    draft = an_own_instructions_version()
    with pytest.raises(InvalidOwnInstructionsBody):
        draft.edit_body(body)
    assert draft.body == BODY


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_the_body_is_checked_again_at_submit(body: str) -> None:
    aggregate = own_instructions()
    stored = an_own_instructions_version(aggregate.id, body=body)  # as loaded
    with pytest.raises(InvalidOwnInstructionsBody):
        submit(stored, aggregate)
    assert (stored.status, stored.validation) == (VersionStatus.DRAFT, None)


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
@pytest.mark.parametrize("body", INVALID_BODIES)
def test_no_version_past_draft_has_an_invalid_body(status: VersionStatus, body: str) -> None:
    with pytest.raises(InvalidOwnInstructionsBody):
        an_own_instructions_version(status=status, body=body)


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_only_a_draft_is_edited(status: VersionStatus) -> None:
    version = an_own_instructions_version(status=status)
    with pytest.raises(VersionNotEditable):
        version.edit_body(OTHER_BODY)
    assert version.body == BODY


# Submit and sign


def test_the_covering_author_signs_at_submit_which_validates() -> None:
    aggregate = own_instructions()
    draft = a_draft(aggregate)
    submit(draft, aggregate)
    assert (draft.status, draft.validated_at) == (VersionStatus.VALIDATED, LATER)
    assert draft.validation is not None
    assert (draft.validation.role, draft.validation.team_id) == ("content_owner", TEAM)
    signature = draft.validation.signatures[0]
    assert (signature.signer_oid, signature.signer_display_name) == (AUTHOR, "Author")


@pytest.mark.parametrize(("covers", "author"), [(False, AUTHOR), (True, None)])
def test_without_a_covering_author_the_stage_waits(covers: bool, author: str | None) -> None:
    aggregate = own_instructions()
    draft = a_draft(aggregate, author_oid=author)
    submit(draft, aggregate, covers=covers)
    assert (draft.status, draft.validated_at) == (VersionStatus.IN_VALIDATION, None)
    assert draft.validation is not None and draft.validation.signatures == ()


def test_a_signature_completes_the_stage() -> None:
    aggregate = own_instructions()
    draft = a_draft(aggregate)
    submit(draft, aggregate, covers=False)
    stage = draft.sign(signer_oid="s", now=LATER, covers=True, signer_display_name="S")
    assert stage.is_complete
    assert (draft.status, draft.validated_at) == (VersionStatus.VALIDATED, LATER)
    assert stage.signatures[0].signer_display_name == "S"


def test_the_stage_is_a_snapshot_and_a_user_signs_once() -> None:
    aggregate = own_instructions(required_signatures=2)
    draft = a_draft(aggregate)
    submit(draft, aggregate)
    aggregate.required_signatures = 1
    assert not draft.is_validated
    with pytest.raises(AlreadySigned):
        draft.sign(signer_oid=AUTHOR, now=LATER, covers=True)
    draft.sign(signer_oid="s", now=LATER, covers=True)
    assert draft.is_validated


def test_a_signer_covers_the_stage() -> None:
    version = an_own_instructions_version(status=VersionStatus.IN_VALIDATION)
    with pytest.raises(OwnInstructionsSignerNotCovering) as caught:
        version.sign(signer_oid="s", now=LATER, covers=False)
    assert isinstance(caught.value, SignerNotCovering)
    assert "countries" not in str(caught.value)
    assert version.status is VersionStatus.IN_VALIDATION


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_only_a_draft_is_submitted(status: VersionStatus) -> None:
    aggregate = own_instructions()
    with pytest.raises(VersionNotSubmittable):
        submit(an_own_instructions_version(aggregate.id, status=status), aggregate)


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.VALIDATED])
def test_only_a_version_in_validation_is_signed(status: VersionStatus) -> None:
    with pytest.raises(VersionNotInValidation):
        an_own_instructions_version(status=status).sign(signer_oid="s", now=LATER, covers=True)


def test_a_version_is_submitted_with_its_own_resource() -> None:
    with pytest.raises(InvalidValue):
        submit(an_own_instructions_version(), own_instructions())


# Active and deprecated


def test_activate_roll_back_and_clear() -> None:
    aggregate = own_instructions()
    first = an_own_instructions_version(aggregate.id, status=VersionStatus.VALIDATED)
    second = an_own_instructions_version(aggregate.id, version=2, status=VersionStatus.VALIDATED)
    for target in (first, second, first, None):
        aggregate.set_active(target, now=LATER)
        assert aggregate.active_version_id == (target.id if target is not None else None)
    assert aggregate.updated_at == LATER


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_only_a_validated_version_is_activated_or_deprecated(status: VersionStatus) -> None:
    aggregate = own_instructions()
    version = an_own_instructions_version(aggregate.id, status=status)
    with pytest.raises(VersionNotActivatable):
        aggregate.set_active(version, now=LATER)
    with pytest.raises(VersionNotDeprecatable):
        version.deprecate(now=LATER, active_version_id=None)
    assert aggregate.active_version_id is None


def test_own_instructions_activate_their_own_versions() -> None:
    with pytest.raises(InvalidValue):
        own_instructions().set_active(
            an_own_instructions_version(status=VersionStatus.VALIDATED), now=LATER
        )


def test_a_deprecated_version_stays_deprecated_and_is_not_activated() -> None:
    aggregate = own_instructions()
    version = an_own_instructions_version(aggregate.id, status=VersionStatus.VALIDATED)
    version.deprecate(now=NOW, active_version_id=None)
    version.deprecate(now=LATER, active_version_id=None)
    assert version.deprecated_at == NOW and version.is_deprecated
    with pytest.raises(VersionNotActivatable):
        aggregate.set_active(version, now=LATER)


def test_the_active_version_is_not_deprecated() -> None:
    version = an_own_instructions_version(status=VersionStatus.VALIDATED)
    with pytest.raises(ActiveVersionDeprecation):
        version.deprecate(now=LATER, active_version_id=version.id)
    assert not version.is_deprecated


# Consistency of a loaded version


@pytest.mark.parametrize(
    "changes",
    [
        {"version": 0},
        {"validated_at": LATER},
        {"deprecated_at": LATER},
        {"validation": an_own_instructions_stage(signed=False)},
        {"status": VersionStatus.IN_VALIDATION},
        {
            "status": VersionStatus.IN_VALIDATION,
            "validation": an_own_instructions_stage(signed=True),
        },
        {"status": VersionStatus.VALIDATED, "validated_at": LATER},
        {
            "status": VersionStatus.VALIDATED,
            "validated_at": LATER,
            "validation": an_own_instructions_stage(signed=False),
        },
    ],
)
def test_an_inconsistent_version_is_refused(changes: dict[str, Any]) -> None:
    given: dict[str, Any] = {
        "id": uuid4(),
        "own_instructions_id": uuid4(),
        "version": 1,
        "label": None,
        "status": VersionStatus.DRAFT,
        "body": BODY,
        "created_at": NOW,
        "validated_at": None,
    }
    with pytest.raises(InvalidValue):
        OwnInstructionsVersion(**{**given, **changes})


def test_a_stage_has_a_known_role_signatures_and_distinct_signers() -> None:
    stage = an_own_instructions_stage(signed=True)
    for changes in (
        {"role": "other"},
        {"required_signatures": 0},
        {"signatures": stage.signatures * 2},
    ):
        with pytest.raises(InvalidValue):
            replace(stage, **changes)
