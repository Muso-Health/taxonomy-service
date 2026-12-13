"""Composition root: manual dependency injection. The ONLY module importing infrastructure.

Every use case goes through one of two entry points, so routers never open transactions:

    await container.run(build_add_term, command)      # a write: one transaction
    await container.query(build_list_versions, request)  # a read: one read-only snapshot
    await container.call(build_sign_version, command)  # read, ask membership, then write
"""

import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Self

from apps.api.auth import ServiceKey, TokenVerifier
from config.settings import Settings
from taxonomy.application.active import DeprecateVersionHandler, SetActiveVersionHandler
from taxonomy.application.analysis_profile_authorization import AsAnalysisProfileOwner
from taxonomy.application.analysis_profile_governance import (
    DeprecateAnalysisProfileVersion,
    DeprecateAnalysisProfileVersionWrite,
    GetAnalysisProfileValidationReader,
    SetActiveAnalysisProfileVersion,
    SetActiveAnalysisProfileVersionWrite,
    SignAnalysisProfileVersionHandler,
    SubmitAnalysisProfileVersionHandler,
)
from taxonomy.application.analysis_profiles import (
    AnalysisProfileDetailReader,
    CreateAnalysisProfileHandler,
    OpenAnalysisProfileDraft,
    OpenAnalysisProfileDraftWrite,
    ResolveAnalysisProfileReader,
    SetAnalysisProfileReferences,
    set_analysis_profile_references,
)
from taxonomy.application.authorization import AsContentOwner, TaxonomyDetailReader
from taxonomy.application.own_instructions import (
    CreateOwnInstructionsHandler,
    EditOwnInstructionsBody,
    OpenOwnInstructionsDraft,
    OpenOwnInstructionsDraftWrite,
    OwnInstructionsDetailReader,
    ResolveOwnInstructionsReader,
    edit_own_instructions_body,
)
from taxonomy.application.own_instructions_authorization import AsOwnInstructionsOwner
from taxonomy.application.own_instructions_governance import (
    DeprecateOwnInstructionsVersion,
    DeprecateOwnInstructionsVersionWrite,
    GetOwnInstructionsValidationReader,
    SetActiveOwnInstructionsVersion,
    SetActiveOwnInstructionsVersionWrite,
    SignOwnInstructionsVersionHandler,
    SubmitOwnInstructionsVersionHandler,
)
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.application.prompt_authorization import AsPromptOwner
from taxonomy.application.prompt_governance import (
    DeprecatePromptVersion,
    DeprecatePromptVersionWrite,
    GetPromptValidationReader,
    SetActivePromptVersion,
    SetActivePromptVersionWrite,
    SignPromptVersionHandler,
    SubmitPromptVersionHandler,
)
from taxonomy.application.prompts import (
    CreatePromptHandler,
    EditPromptBody,
    OpenPromptDraft,
    OpenPromptDraftWrite,
    PromptDetailReader,
    ResolvePromptReader,
    edit_prompt_body,
)
from taxonomy.application.queries import (
    GetActiveContentReader,
    GetVersionContentReader,
    ListTaxonomiesReader,
    ListVersionsReader,
    ResolveVersionBySlugReader,
    ResolveVersionReader,
    VersionContent,
)
from taxonomy.application.seed import SeedTaxonomyHandler
from taxonomy.application.seed_own_instructions import ImportOwnInstructionsHandler
from taxonomy.application.taxonomies import (
    CreateTaxonomyHandler,
    OpenDraft,
    OpenDraftHandler,
    UpdateTaxonomyHandler,
)
from taxonomy.application.terms import (
    AddTerm,
    AddTermHandler,
    EditTerm,
    EditTermHandler,
    RemoveTerm,
    RemoveTermHandler,
)
from taxonomy.application.validation import (
    GetValidationReader,
    SignVersionHandler,
    SubmitVersionHandler,
)
from taxonomy.domain.model.analysis_profile import AnalysisProfile
from taxonomy.domain.model.analysis_profile_version import AnalysisProfileVersionSummary
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import OwnInstructionsVersionSummary
from taxonomy.domain.model.prompt import Prompt
from taxonomy.domain.model.prompt_version import PromptVersionSummary
from taxonomy.domain.model.version import Term
from taxonomy.infrastructure.acl.catalog_membership import CatalogMembership
from taxonomy.infrastructure.acl.dev_personas import DEV_PERSONAS, DevTokenVerifier
from taxonomy.infrastructure.acl.entra import EntraTokenVerifier
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.engine import build_database
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from taxonomy.infrastructure.time.system_clock import SystemClock

_AUTH_LOG = logging.getLogger("taxonomy.auth")


@dataclass(frozen=True, slots=True)
class Services:
    """What use cases running INSIDE one write transaction need besides the repositories.
    Deliberately no membership: asking it (an HTTP call) there would hold row locks during
    the call; such use cases go through `call` instead."""

    clock: Clock


@dataclass(frozen=True, slots=True)
class Dependencies:
    """For use cases that run their own transactions (around a membership call)."""

    persistence: Persistence
    membership: Membership
    clock: Clock


type WriteBuilder[C, R] = Callable[[Repositories, Services], Callable[[C], Awaitable[R]]]
type CallBuilder[C, R] = Callable[[Dependencies], Callable[[C], Awaitable[R]]]
type ReadBuilder[P, R] = Callable[[Repositories], Callable[[P], Awaitable[R]]]


class Container:
    def __init__(
        self,
        token_verifier: TokenVerifier,
        persistence: Persistence,
        *,
        membership: Membership | None = None,
        clock: Clock | None = None,
        on_close: Callable[[], Awaitable[None]] | None = None,
        service_read_key: str | None = None,
    ) -> None:
        self.token_verifier = token_verifier
        self.service_key = ServiceKey(service_read_key)
        self.persistence = persistence
        self.membership: Membership = membership or InMemoryMembership()
        self.clock: Clock = clock or SystemClock()
        self._on_close = on_close

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        verifier = token_verifier_for(settings)
        persistence = database_persistence(settings)
        membership = membership_for(settings)
        read_key = settings.service_read_key
        return cls(
            service_read_key=read_key.get_secret_value() if read_key is not None else None,
            token_verifier=verifier,
            persistence=persistence,
            membership=membership,
            on_close=membership.aclose if isinstance(membership, CatalogMembership) else None,
        )

    @classmethod
    def for_database(cls, settings: Settings) -> Self:
        """For operational commands (the seed), run like the migration: the database
        settings only. No caller is served (every token is refused) and membership covers
        nobody."""
        return cls(token_verifier=_NoCallers(), persistence=database_persistence(settings))

    @classmethod
    def for_import(cls, settings: Settings) -> Self:
        """For the own instructions import: the database settings and the configured
        membership provider (the import signs, so its author's coverage is really asked).
        No caller is served (every token is refused)."""
        membership = membership_for(settings)
        return cls(
            token_verifier=_NoCallers(),
            persistence=database_persistence(settings),
            membership=membership,
            on_close=membership.aclose if isinstance(membership, CatalogMembership) else None,
        )

    @classmethod
    def in_memory(
        cls,
        *,
        token_verifier: TokenVerifier,
        membership: Membership | None = None,
        clock: Clock | None = None,
        service_read_key: str | None = None,
    ) -> Self:
        """No database at all: for fast tests and local experiments."""
        return cls(
            service_read_key=service_read_key,
            token_verifier=token_verifier,
            persistence=InMemoryPersistence(),
            membership=membership or InMemoryMembership(),
            clock=clock,
        )

    async def run[C, R](self, build: WriteBuilder[C, R], command: C) -> R:
        services = Services(clock=self.clock)
        async with self.persistence.writing() as repos:
            return await build(repos, services)(command)

    async def call[C, R](self, build: CallBuilder[C, R], command: C) -> R:
        """For a use case asking membership (an HTTP call in production): it reads, asks
        with no transaction open, then writes, through its own short transactions."""
        dependencies = Dependencies(self.persistence, self.membership, self.clock)
        return await build(dependencies)(command)

    async def query[P, R](self, build: ReadBuilder[P, R], request: P) -> R:
        async with self.persistence.reading() as repos:
            return await build(repos)(request)

    async def aclose(self) -> None:
        if self._on_close is not None:
            await self._on_close()
        await self.persistence.aclose()


class _NoCallers:
    async def verify(self, token: str) -> None:
        return None


def database_persistence(settings: Settings) -> PostgresPersistence:
    database = build_database(settings)
    return PostgresPersistence(
        database.engine,
        readiness_timeout_seconds=settings.db_readiness_timeout_seconds,
        on_close=database.dispose,
    )


_CLOUD_RUN_MARKERS = ("K_SERVICE", "CLOUD_RUN_JOB")


def ensure_not_on_cloud_run(what: str) -> None:
    """Development-only features refuse to run on Cloud Run: a service sets K_SERVICE, a job
    CLOUD_RUN_JOB (even empty counts)."""
    for variable in _CLOUD_RUN_MARKERS:
        if variable in os.environ:
            raise RuntimeError(
                f"{what} is for local development and refuses to run on Cloud Run "
                f"({variable} is set)"
            )


def token_verifier_for(settings: Settings) -> TokenVerifier:
    if settings.auth_mode == "dev":
        ensure_not_on_cloud_run("TAXONOMY_AUTH_MODE=dev")
        _AUTH_LOG.warning(
            "TAXONOMY_AUTH_MODE=dev: the fixed dev-persona tokens are accepted WITHOUT any "
            "verification. Local development only; never expose this server."
        )
        return DevTokenVerifier()
    if not settings.entra_tenant_id or not settings.entra_client_id:
        raise ValueError("TAXONOMY_ENTRA_TENANT_ID and TAXONOMY_ENTRA_CLIENT_ID are required")
    return EntraTokenVerifier(
        jwks_url=settings.entra_jwks_url,
        issuer=settings.expected_issuer,
        audience=settings.entra_client_id,
        tenant_id=settings.entra_tenant_id,
        required_scope=settings.entra_required_scope,
    )


def membership_for(settings: Settings) -> Membership:
    """By TAXONOMY_MEMBERSHIP_PROVIDER. "catalog": the data catalog's coverage endpoint
    (refuses to start without its URL and service key). "dev": the in-memory fake where the
    admin and editor personas cover every team and the reader none (refused on Cloud Run)."""
    if settings.effective_membership_provider == "dev":
        ensure_not_on_cloud_run("TAXONOMY_MEMBERSHIP_PROVIDER=dev")
        membership = InMemoryMembership()
        for persona in DEV_PERSONAS:
            if persona.name in ("admin", "editor"):
                membership.grant_every_team(persona.oid)
        return membership
    key = settings.catalog_service_key
    if not settings.catalog_url or key is None or not key.get_secret_value().strip():
        raise ValueError(
            "TAXONOMY_CATALOG_URL and TAXONOMY_CATALOG_SERVICE_KEY are required with the "
            "catalog membership provider"
        )
    return CatalogMembership(
        base_url=settings.catalog_url,
        service_key=key.get_secret_value().strip(),
        timeout_seconds=settings.catalog_timeout_seconds,
    )


# Use-case builders, passed by routers to Container.run / Container.query.


def build_seed_taxonomy(repos: Repositories, services: Services) -> SeedTaxonomyHandler:
    return SeedTaxonomyHandler(repos.taxonomies, repos.versions, services.clock)


def build_create_taxonomy(deps: Dependencies) -> CreateTaxonomyHandler:
    return CreateTaxonomyHandler(deps.persistence, deps.membership, deps.clock)


def build_update_taxonomy(deps: Dependencies) -> UpdateTaxonomyHandler:
    return UpdateTaxonomyHandler(deps.persistence, deps.membership, deps.clock)


# Editing: only for a caller covering the content owner team (checked before the write).


def build_open_draft(deps: Dependencies) -> AsContentOwner[OpenDraft, VersionContent]:
    return AsContentOwner(
        deps.persistence,
        deps.membership,
        lambda repos: OpenDraftHandler(repos.taxonomies, repos.versions, deps.clock),
    )


def build_add_term(deps: Dependencies) -> AsContentOwner[AddTerm, Term]:
    return AsContentOwner(
        deps.persistence, deps.membership, lambda repos: AddTermHandler(repos.versions)
    )


def build_edit_term(deps: Dependencies) -> AsContentOwner[EditTerm, Term]:
    return AsContentOwner(
        deps.persistence, deps.membership, lambda repos: EditTermHandler(repos.versions)
    )


def build_remove_term(deps: Dependencies) -> AsContentOwner[RemoveTerm, None]:
    return AsContentOwner(
        deps.persistence, deps.membership, lambda repos: RemoveTermHandler(repos.versions)
    )


def build_submit_version(deps: Dependencies) -> SubmitVersionHandler:
    return SubmitVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_sign_version(deps: Dependencies) -> SignVersionHandler:
    return SignVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_set_active_version(deps: Dependencies) -> SetActiveVersionHandler:
    return SetActiveVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_deprecate_version(deps: Dependencies) -> DeprecateVersionHandler:
    return DeprecateVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_get_validation(repos: Repositories) -> GetValidationReader:
    return GetValidationReader(repos.versions)


def build_list_taxonomies(repos: Repositories) -> ListTaxonomiesReader:
    return ListTaxonomiesReader(repos.taxonomies, repos.versions)


def build_get_taxonomy(deps: Dependencies) -> TaxonomyDetailReader:
    return TaxonomyDetailReader(deps.persistence, deps.membership)


def build_list_versions(repos: Repositories) -> ListVersionsReader:
    return ListVersionsReader(repos.taxonomies, repos.versions)


def build_get_version_content(repos: Repositories) -> GetVersionContentReader:
    return GetVersionContentReader(repos.versions)


def build_get_active_content(repos: Repositories) -> GetActiveContentReader:
    return GetActiveContentReader(repos.taxonomies, repos.versions)


def build_resolve_version(repos: Repositories) -> ResolveVersionReader:
    return ResolveVersionReader(repos.taxonomies, repos.versions)


def build_resolve_version_by_slug(repos: Repositories) -> ResolveVersionBySlugReader:
    return ResolveVersionBySlugReader(repos.taxonomies, repos.versions)


# Prompts: the writes on an existing prompt are for a caller covering its content owner team.


def build_create_prompt(deps: Dependencies) -> CreatePromptHandler:
    return CreatePromptHandler(deps.persistence, deps.membership, deps.clock)


def build_get_prompt(deps: Dependencies) -> PromptDetailReader:
    return PromptDetailReader(deps.persistence, deps.membership)


def build_open_prompt_draft(
    deps: Dependencies,
) -> AsPromptOwner[OpenPromptDraft, PromptVersionSummary]:
    return AsPromptOwner(deps.persistence, deps.membership, OpenPromptDraftWrite(deps.clock))


def build_edit_prompt_body(
    deps: Dependencies,
) -> AsPromptOwner[EditPromptBody, PromptVersionSummary]:
    return AsPromptOwner(deps.persistence, deps.membership, edit_prompt_body)


def build_submit_prompt_version(deps: Dependencies) -> SubmitPromptVersionHandler:
    return SubmitPromptVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_sign_prompt_version(deps: Dependencies) -> SignPromptVersionHandler:
    return SignPromptVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_set_active_prompt_version(
    deps: Dependencies,
) -> AsPromptOwner[SetActivePromptVersion, Prompt]:
    return AsPromptOwner(deps.persistence, deps.membership, SetActivePromptVersionWrite(deps.clock))


def build_deprecate_prompt_version(
    deps: Dependencies,
) -> AsPromptOwner[DeprecatePromptVersion, PromptVersionSummary]:
    return AsPromptOwner(deps.persistence, deps.membership, DeprecatePromptVersionWrite(deps.clock))


def build_get_prompt_validation(repos: Repositories) -> GetPromptValidationReader:
    return GetPromptValidationReader(repos.prompts, repos.prompt_versions)


def build_resolve_prompt(repos: Repositories) -> ResolvePromptReader:
    return ResolvePromptReader(repos.prompts, repos.prompt_versions)


# Own instructions: the writes on existing ones are for a caller covering their content owner team.


def build_create_own_instructions(deps: Dependencies) -> CreateOwnInstructionsHandler:
    return CreateOwnInstructionsHandler(deps.persistence, deps.membership, deps.clock)


def build_get_own_instructions(deps: Dependencies) -> OwnInstructionsDetailReader:
    return OwnInstructionsDetailReader(deps.persistence, deps.membership)


def build_open_own_instructions_draft(
    deps: Dependencies,
) -> AsOwnInstructionsOwner[OpenOwnInstructionsDraft, OwnInstructionsVersionSummary]:
    return AsOwnInstructionsOwner(
        deps.persistence, deps.membership, OpenOwnInstructionsDraftWrite(deps.clock)
    )


def build_edit_own_instructions_body(
    deps: Dependencies,
) -> AsOwnInstructionsOwner[EditOwnInstructionsBody, OwnInstructionsVersionSummary]:
    return AsOwnInstructionsOwner(deps.persistence, deps.membership, edit_own_instructions_body)


def build_submit_own_instructions_version(
    deps: Dependencies,
) -> SubmitOwnInstructionsVersionHandler:
    return SubmitOwnInstructionsVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_sign_own_instructions_version(deps: Dependencies) -> SignOwnInstructionsVersionHandler:
    return SignOwnInstructionsVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_set_active_own_instructions_version(
    deps: Dependencies,
) -> AsOwnInstructionsOwner[SetActiveOwnInstructionsVersion, OwnInstructions]:
    return AsOwnInstructionsOwner(
        deps.persistence, deps.membership, SetActiveOwnInstructionsVersionWrite(deps.clock)
    )


def build_deprecate_own_instructions_version(
    deps: Dependencies,
) -> AsOwnInstructionsOwner[DeprecateOwnInstructionsVersion, OwnInstructionsVersionSummary]:
    return AsOwnInstructionsOwner(
        deps.persistence, deps.membership, DeprecateOwnInstructionsVersionWrite(deps.clock)
    )


def build_get_own_instructions_validation(
    repos: Repositories,
) -> GetOwnInstructionsValidationReader:
    return GetOwnInstructionsValidationReader(
        repos.own_instructions, repos.own_instructions_versions
    )


def build_resolve_own_instructions(repos: Repositories) -> ResolveOwnInstructionsReader:
    return ResolveOwnInstructionsReader(repos.own_instructions, repos.own_instructions_versions)


def build_import_own_instructions(deps: Dependencies) -> ImportOwnInstructionsHandler:
    return ImportOwnInstructionsHandler(deps.persistence, deps.membership, deps.clock)


# Analysis profiles: the writes on an existing one are for a caller covering its content owner
# team; submit and sign resolve its references.


def build_create_analysis_profile(deps: Dependencies) -> CreateAnalysisProfileHandler:
    return CreateAnalysisProfileHandler(deps.persistence, deps.membership, deps.clock)


def build_get_analysis_profile(deps: Dependencies) -> AnalysisProfileDetailReader:
    return AnalysisProfileDetailReader(deps.persistence, deps.membership)


def build_open_analysis_profile_draft(
    deps: Dependencies,
) -> AsAnalysisProfileOwner[OpenAnalysisProfileDraft, AnalysisProfileVersionSummary]:
    return AsAnalysisProfileOwner(
        deps.persistence, deps.membership, OpenAnalysisProfileDraftWrite(deps.clock)
    )


def build_set_analysis_profile_references(
    deps: Dependencies,
) -> AsAnalysisProfileOwner[SetAnalysisProfileReferences, AnalysisProfileVersionSummary]:
    return AsAnalysisProfileOwner(
        deps.persistence, deps.membership, set_analysis_profile_references
    )


def build_submit_analysis_profile_version(
    deps: Dependencies,
) -> SubmitAnalysisProfileVersionHandler:
    return SubmitAnalysisProfileVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_sign_analysis_profile_version(deps: Dependencies) -> SignAnalysisProfileVersionHandler:
    return SignAnalysisProfileVersionHandler(deps.persistence, deps.membership, deps.clock)


def build_set_active_analysis_profile_version(
    deps: Dependencies,
) -> AsAnalysisProfileOwner[SetActiveAnalysisProfileVersion, AnalysisProfile]:
    return AsAnalysisProfileOwner(
        deps.persistence, deps.membership, SetActiveAnalysisProfileVersionWrite(deps.clock)
    )


def build_deprecate_analysis_profile_version(
    deps: Dependencies,
) -> AsAnalysisProfileOwner[DeprecateAnalysisProfileVersion, AnalysisProfileVersionSummary]:
    return AsAnalysisProfileOwner(
        deps.persistence, deps.membership, DeprecateAnalysisProfileVersionWrite(deps.clock)
    )


def build_get_analysis_profile_validation(
    repos: Repositories,
) -> GetAnalysisProfileValidationReader:
    return GetAnalysisProfileValidationReader(
        repos.analysis_profiles, repos.analysis_profile_versions
    )


def build_resolve_analysis_profile(repos: Repositories) -> ResolveAnalysisProfileReader:
    return ResolveAnalysisProfileReader(repos)
