from datetime import datetime
from typing import Any
from uuid import uuid4

import pytest

from taxonomy.domain.errors import (
    ActiveVersionDeprecation,
    AlreadySigned,
    InvalidPromptBody,
    InvalidValue,
    PromptSignerNotCovering,
    SignerNotCovering,
    VersionAlreadyOpen,
    VersionNotActivatable,
    VersionNotDeprecatable,
    VersionNotEditable,
    VersionNotInValidation,
    VersionNotSubmittable,
)
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptVersion
from taxonomy.domain.model.version import VersionStatus
from tests.taxonomy.domain.builders import AUTHOR, LATER, NOW, TEAM
from tests.taxonomy.domain.prompt_builders import (
    BODY,
    a_prompt,
    a_prompt_stage,
    a_prompt_version,
)

OTHER_BODY = "Other: {taxonomy}"
VALID_BODIES = ["No placeholder", "taxonomy", "{taxonomy}", "Before {taxonomy} after"]
INVALID_BODIES = [
    "",
    "  \n",
    "{taxonomy} {taxonomy}",
    "{taxonomy}{taxonomy}{taxonomy}",
    "{{taxonomy}}",
    "{taxonomy",
    "taxonomy}",
    "{ taxonomy }",
    "{Taxonomy}",
    "{fields}",
    "{taxonomy} {fields}",
    "{taxonomy} {",
    "} {taxonomy}",
    "{}",
    "{tax{taxonomy}onomy}",
]


def submit(
    version: PromptVersion, prompt: Prompt, *, covers: bool = True, now: datetime = LATER
) -> None:
    version.submit(stage_id=uuid4(), prompt=prompt, now=now, author_covers=covers)


def a_draft(prompt: Prompt, **overrides: Any) -> PromptVersion:
    given: dict[str, Any] = {
        "id": uuid4(),
        "prompt_id": prompt.id,
        "now": NOW,
        "body": BODY,
        "author_oid": AUTHOR,
        "author_display_name": "Author",
    }
    return PromptVersion.first_draft(**{**given, **overrides})


# The prompt


def test_a_prompt_is_created_without_an_active_version_and_needs_one_signature() -> None:
    prompt = a_prompt()
    assert (prompt.key, prompt.name, prompt.active_version_id) == ("analyzer", "Analyzer", None)
    assert prompt.content_owner_team_id == TEAM
    assert prompt.required_signatures == 1


def test_a_prompt_is_global() -> None:
    assert not hasattr(a_prompt(), "countries")
    assert not hasattr(a_prompt_stage(signed=False), "countries")
    assert not hasattr(a_prompt_version(), "terms")


@pytest.mark.parametrize("key", ["", "Analyzer", "a b", "-a", "a" * 101])
def test_a_key_is_a_slug(key: str) -> None:
    with pytest.raises(InvalidValue):
        a_prompt(key=key)


def test_a_prompt_needs_a_signature() -> None:
    with pytest.raises(InvalidValue):
        a_prompt(required_signatures=0)


# Drafts


def test_the_first_draft_is_version_1() -> None:
    draft = a_draft(a_prompt(), label=" first ")
    assert (draft.version, draft.status, draft.body) == (1, VersionStatus.DRAFT, BODY)
    assert (draft.label, draft.validation, draft.validated_at) == ("first", None, None)
    assert (draft.author_oid, draft.author_display_name) == (AUTHOR, "Author")


def test_a_draft_may_be_opened_before_its_body_is_written() -> None:
    assert a_draft(a_prompt(), body=None).body == ""


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_a_given_first_body_is_validated(body: str) -> None:
    with pytest.raises(InvalidPromptBody):
        a_draft(a_prompt(), body=body)


def test_the_next_draft_copies_the_body_under_the_next_number() -> None:
    prompt = a_prompt()
    first = a_prompt_version(prompt.id, status=VersionStatus.VALIDATED)
    third = a_prompt_version(prompt.id, version=3, status=VersionStatus.VALIDATED, body=OTHER_BODY)
    draft = PromptVersion.next_draft(
        id=uuid4(),
        prompt_id=prompt.id,
        existing=[first.summary(), third.summary()],
        now=LATER,
        copy_of=first,
        author_oid="b",
    )
    assert (draft.version, draft.body, draft.author_oid) == (4, BODY, "b")
    draft.edit_body(OTHER_BODY)
    assert first.body == BODY


def test_a_draft_copies_a_version_of_its_own_prompt() -> None:
    with pytest.raises(InvalidValue):
        PromptVersion.next_draft(
            id=uuid4(), prompt_id=uuid4(), existing=[], now=NOW, copy_of=a_prompt_version()
        )


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_one_version_is_open_at_a_time(status: VersionStatus) -> None:
    prompt = a_prompt()
    with pytest.raises(VersionAlreadyOpen) as caught:
        PromptVersion.next_draft(
            id=uuid4(),
            prompt_id=prompt.id,
            existing=[a_prompt_version(prompt.id, status=status).summary()],
            now=NOW,
            copy_of=None,
        )
    assert (caught.value.version, caught.value.status) == (1, status.value)


# The body


def test_a_body_is_kept_exactly_as_given() -> None:
    draft = a_prompt_version()
    draft.edit_body("  A {taxonomy} é\r\n\n")
    assert draft.body == "  A {taxonomy} é\r\n\n"


@pytest.mark.parametrize("body", VALID_BODIES)
def test_the_placeholder_is_optional(body: str) -> None:
    prompt = a_prompt()
    assert a_draft(prompt, body=body).body == body
    draft = a_draft(prompt)
    draft.edit_body(body)
    submit(draft, prompt)
    assert (draft.status, draft.body) == (VersionStatus.VALIDATED, body)


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_an_invalid_body_is_refused_and_the_draft_unchanged(body: str) -> None:
    draft = a_prompt_version()
    with pytest.raises(InvalidPromptBody):
        draft.edit_body(body)
    assert draft.body == BODY


@pytest.mark.parametrize("body", INVALID_BODIES)
def test_the_body_is_checked_again_at_submit(body: str) -> None:
    prompt = a_prompt()
    stored = a_prompt_version(prompt.id, body=body)  # as loaded, whatever wrote it
    with pytest.raises(InvalidPromptBody):
        submit(stored, prompt)
    assert (stored.status, stored.validation) == (VersionStatus.DRAFT, None)


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
@pytest.mark.parametrize("body", INVALID_BODIES)
def test_no_version_past_draft_has_an_invalid_body(status: VersionStatus, body: str) -> None:
    with pytest.raises(InvalidPromptBody):
        a_prompt_version(status=status, body=body)


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_only_a_draft_is_edited(status: VersionStatus) -> None:
    version = a_prompt_version(status=status)
    with pytest.raises(VersionNotEditable):
        version.edit_body(OTHER_BODY)
    assert version.body == BODY


# Submit and sign


def test_the_covering_author_signs_at_submit_which_validates() -> None:
    prompt = a_prompt()
    draft = a_draft(prompt)
    submit(draft, prompt)
    assert (draft.status, draft.validated_at) == (VersionStatus.VALIDATED, LATER)
    assert draft.validation is not None
    assert (draft.validation.role, draft.validation.team_id) == ("content_owner", TEAM)
    signature = draft.validation.signatures[0]
    assert (signature.signer_oid, signature.signer_display_name) == (AUTHOR, "Author")


@pytest.mark.parametrize(("covers", "author"), [(False, AUTHOR), (True, None)])
def test_without_a_covering_author_the_stage_waits(covers: bool, author: str | None) -> None:
    prompt = a_prompt()
    draft = a_draft(prompt, author_oid=author)
    submit(draft, prompt, covers=covers)
    assert (draft.status, draft.validated_at) == (VersionStatus.IN_VALIDATION, None)
    assert draft.validation is not None and draft.validation.signatures == ()


def test_a_signature_completes_the_stage() -> None:
    prompt = a_prompt()
    draft = a_draft(prompt)
    submit(draft, prompt, covers=False)
    stage = draft.sign(signer_oid="s", now=LATER, covers=True, signer_display_name="S")
    assert stage.is_complete
    assert (draft.status, draft.validated_at) == (VersionStatus.VALIDATED, LATER)


def test_the_stage_is_a_snapshot_and_a_user_signs_once() -> None:
    prompt = a_prompt(required_signatures=2)
    draft = a_draft(prompt)
    submit(draft, prompt)
    prompt.required_signatures = 1
    assert not draft.is_validated
    with pytest.raises(AlreadySigned):
        draft.sign(signer_oid=AUTHOR, now=LATER, covers=True)
    draft.sign(signer_oid="s", now=LATER, covers=True)
    assert draft.is_validated


def test_a_signer_covers_the_stage() -> None:
    version = a_prompt_version(status=VersionStatus.IN_VALIDATION)
    with pytest.raises(PromptSignerNotCovering) as caught:
        version.sign(signer_oid="s", now=LATER, covers=False)
    assert isinstance(caught.value, SignerNotCovering)
    assert "countries" not in str(caught.value)
    assert version.status is VersionStatus.IN_VALIDATION


@pytest.mark.parametrize("status", [VersionStatus.IN_VALIDATION, VersionStatus.VALIDATED])
def test_only_a_draft_is_submitted(status: VersionStatus) -> None:
    prompt = a_prompt()
    with pytest.raises(VersionNotSubmittable):
        submit(a_prompt_version(prompt.id, status=status), prompt)


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.VALIDATED])
def test_only_a_version_in_validation_is_signed(status: VersionStatus) -> None:
    with pytest.raises(VersionNotInValidation):
        a_prompt_version(status=status).sign(signer_oid="s", now=LATER, covers=True)


def test_a_version_is_submitted_with_its_own_prompt() -> None:
    with pytest.raises(InvalidValue):
        submit(a_prompt_version(), a_prompt())


# Active and deprecated


def test_activate_roll_back_and_clear() -> None:
    prompt = a_prompt()
    first = a_prompt_version(prompt.id, status=VersionStatus.VALIDATED)
    second = a_prompt_version(prompt.id, version=2, status=VersionStatus.VALIDATED)
    for target in (first, second, first, None):
        prompt.set_active(target, now=LATER)
        assert prompt.active_version_id == (target.id if target is not None else None)
    assert prompt.updated_at == LATER


@pytest.mark.parametrize("status", [VersionStatus.DRAFT, VersionStatus.IN_VALIDATION])
def test_only_a_validated_version_is_activated_or_deprecated(status: VersionStatus) -> None:
    prompt = a_prompt()
    version = a_prompt_version(prompt.id, status=status)
    with pytest.raises(VersionNotActivatable):
        prompt.set_active(version, now=LATER)
    with pytest.raises(VersionNotDeprecatable):
        version.deprecate(now=LATER, active_version_id=None)
    assert prompt.active_version_id is None


def test_a_prompt_activates_its_own_versions() -> None:
    with pytest.raises(InvalidValue):
        a_prompt().set_active(a_prompt_version(status=VersionStatus.VALIDATED), now=LATER)


def test_a_deprecated_version_stays_deprecated_and_is_not_activated() -> None:
    prompt = a_prompt()
    version = a_prompt_version(prompt.id, status=VersionStatus.VALIDATED)
    version.deprecate(now=NOW, active_version_id=None)
    version.deprecate(now=LATER, active_version_id=None)
    assert version.deprecated_at == NOW and version.is_deprecated
    with pytest.raises(VersionNotActivatable):
        prompt.set_active(version, now=LATER)


def test_the_active_version_is_not_deprecated() -> None:
    version = a_prompt_version(status=VersionStatus.VALIDATED)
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
        {"validation": a_prompt_stage(signed=False)},
        {"status": VersionStatus.IN_VALIDATION},
        {"status": VersionStatus.IN_VALIDATION, "validation": a_prompt_stage(signed=True)},
        {"status": VersionStatus.VALIDATED, "validated_at": LATER},
        {
            "status": VersionStatus.VALIDATED,
            "validated_at": LATER,
            "validation": a_prompt_stage(signed=False),
        },
    ],
)
def test_an_inconsistent_version_is_refused(changes: dict[str, Any]) -> None:
    given: dict[str, Any] = {
        "id": uuid4(),
        "prompt_id": uuid4(),
        "version": 1,
        "label": None,
        "status": VersionStatus.DRAFT,
        "body": BODY,
        "created_at": NOW,
        "validated_at": None,
    }
    with pytest.raises(InvalidValue):
        PromptVersion(**{**given, **changes})


def test_a_stage_has_a_known_role_signatures_and_distinct_signers() -> None:
    from dataclasses import replace

    stage = a_prompt_stage(signed=True)
    for changes in (
        {"role": "other"},
        {"required_signatures": 0},
        {"signatures": stage.signatures * 2},
    ):
        with pytest.raises(InvalidValue):
            replace(stage, **changes)
