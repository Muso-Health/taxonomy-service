"""What makes a profile version's references valid, and their resolved content: each
referenced version exists in this environment and is validated (a deprecated one still
counts: it stays validated content), and the prompt holds the taxonomy placeholder exactly
once. The digest of the resolved content is the profile version's identity across
environments. Reads other aggregates, so it lives here, not in the domain."""

from dataclasses import dataclass

from taxonomy.application.errors import (
    ProfilePromptPlaceholder,
    ProfileReferenceNotFound,
    ProfileReferenceNotValidated,
)
from taxonomy.application.ports.persistence import Repositories
from taxonomy.application.queries import VersionContent, content_of
from taxonomy.domain.model.analysis_profile_version import ProfileReferences
from taxonomy.domain.model.own_instructions_version import OwnInstructionsVersionSummary
from taxonomy.domain.model.profile_digest import profile_digest
from taxonomy.domain.model.prompt_version import TAXONOMY_PLACEHOLDER, PromptVersionSummary


@dataclass(frozen=True, slots=True)
class ResolvedProfileContent:
    """The three referenced versions, resolved and checked, and the digest of their content."""

    references: ProfileReferences
    taxonomy: VersionContent
    prompt: PromptVersionSummary
    own_instructions: OwnInstructionsVersionSummary
    digest: str


def _ensure_validated(what: str, is_validated: bool, status: str) -> None:
    if not is_validated:
        raise ProfileReferenceNotValidated(what, status)


async def resolve_profile_content(
    repos: Repositories, references: ProfileReferences
) -> ResolvedProfileContent:
    """ProfileIncoherent unless every reference resolves to a validated version and the
    prompt fits; else the content and its digest."""
    taxonomy_what = f"taxonomy {references.taxonomy_slug!r} version {references.taxonomy_version}"
    found = await repos.taxonomies.list(slug=references.taxonomy_slug)
    taxonomy_version = (
        await repos.versions.get(found[0].id, references.taxonomy_version) if found else None
    )
    if taxonomy_version is None:
        raise ProfileReferenceNotFound(taxonomy_what)
    _ensure_validated(taxonomy_what, taxonomy_version.is_validated, taxonomy_version.status.value)

    prompt_what = f"prompt {references.prompt_key!r} version {references.prompt_version}"
    prompt = await repos.prompts.get(references.prompt_key)
    prompt_version = (
        await repos.prompt_versions.get(prompt.id, references.prompt_version) if prompt else None
    )
    if prompt_version is None:
        raise ProfileReferenceNotFound(prompt_what)
    _ensure_validated(prompt_what, prompt_version.is_validated, prompt_version.status.value)
    placeholders = prompt_version.body.count(TAXONOMY_PLACEHOLDER)
    if placeholders != 1:
        raise ProfilePromptPlaceholder(prompt_what, TAXONOMY_PLACEHOLDER, placeholders)

    own_what = (
        f"own instructions {references.own_instructions_key!r} "
        f"version {references.own_instructions_version}"
    )
    own = await repos.own_instructions.get(references.own_instructions_key)
    own_version = (
        await repos.own_instructions_versions.get(own.id, references.own_instructions_version)
        if own
        else None
    )
    if own_version is None:
        raise ProfileReferenceNotFound(own_what)
    _ensure_validated(own_what, own_version.is_validated, own_version.status.value)

    taxonomy = content_of(taxonomy_version)
    return ResolvedProfileContent(
        references=references,
        taxonomy=taxonomy,
        prompt=prompt_version.summary(),
        own_instructions=own_version.summary(),
        digest=profile_digest(taxonomy.terms, prompt_version.body, own_version.body),
    )
