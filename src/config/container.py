"""Composition root: manual dependency injection. The ONLY module importing infrastructure.

Every use case goes through one of two entry points, so routers never open transactions:

    await container.run(build_add_term, command)      # a write: one transaction
    await container.query(build_get_taxonomy, request)  # a read: one read-only snapshot
"""

import logging
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Self

from apps.api.auth import TokenVerifier
from config.settings import Settings
from taxonomy.application.active import DeprecateVersionHandler, SetActiveVersionHandler
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.application.queries import (
    GetActiveContentReader,
    GetTaxonomyReader,
    GetVersionContentReader,
    ListTaxonomiesReader,
    ListVersionsReader,
)
from taxonomy.application.taxonomies import (
    CreateTaxonomyHandler,
    OpenDraftHandler,
    UpdateTaxonomyHandler,
)
from taxonomy.application.terms import AddTermHandler, EditTermHandler, RemoveTermHandler
from taxonomy.application.validation import (
    GetValidationReader,
    SignVersionHandler,
    SubmitVersionHandler,
)
from taxonomy.infrastructure.acl.dev_personas import DEV_PERSONAS, DevTokenVerifier
from taxonomy.infrastructure.acl.entra import EntraTokenVerifier
from taxonomy.infrastructure.acl.no_membership import NoMembership
from taxonomy.infrastructure.memory.membership import InMemoryMembership
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.engine import build_engine
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from taxonomy.infrastructure.time.system_clock import SystemClock

_AUTH_LOG = logging.getLogger("taxonomy.auth")


@dataclass(frozen=True, slots=True)
class Services:
    """What write use cases need besides the repositories."""

    clock: Clock
    membership: Membership


type WriteBuilder[C, R] = Callable[[Repositories, Services], Callable[[C], Awaitable[R]]]
type ReadBuilder[P, R] = Callable[[Repositories], Callable[[P], Awaitable[R]]]


class Container:
    def __init__(
        self,
        token_verifier: TokenVerifier,
        persistence: Persistence,
        *,
        membership: Membership | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.token_verifier = token_verifier
        self.persistence = persistence
        self.membership: Membership = membership or NoMembership()
        self.clock: Clock = clock or SystemClock()

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        verifier = token_verifier_for(settings)
        persistence = PostgresPersistence(
            build_engine(settings),
            readiness_timeout_seconds=settings.db_readiness_timeout_seconds,
        )
        return cls(
            token_verifier=verifier, persistence=persistence, membership=membership_for(settings)
        )

    @classmethod
    def in_memory(
        cls,
        *,
        token_verifier: TokenVerifier,
        membership: Membership | None = None,
        clock: Clock | None = None,
    ) -> Self:
        """No database at all: for fast tests and local experiments."""
        return cls(
            token_verifier=token_verifier,
            persistence=InMemoryPersistence(),
            membership=membership or InMemoryMembership(),
            clock=clock,
        )

    async def run[C, R](self, build: WriteBuilder[C, R], command: C) -> R:
        services = Services(clock=self.clock, membership=self.membership)
        async with self.persistence.writing() as repos:
            return await build(repos, services)(command)

    async def query[P, R](self, build: ReadBuilder[P, R], request: P) -> R:
        async with self.persistence.reading() as repos:
            return await build(repos)(request)

    async def aclose(self) -> None:
        await self.persistence.aclose()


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
    """The data catalog adapter is not built yet. Dev mode: the admin and editor personas
    cover every team (the reader none); otherwise nobody covers anything (fail closed)."""
    if settings.auth_mode == "dev":
        ensure_not_on_cloud_run("TAXONOMY_AUTH_MODE=dev")
        membership = InMemoryMembership()
        for persona in DEV_PERSONAS:
            if persona.name in ("admin", "editor"):
                membership.grant_every_team(persona.oid)
        return membership
    _AUTH_LOG.warning(
        "No team membership adapter yet: governance actions (submit, sign, activate, "
        "deprecate, taxonomy changes) are refused for everyone."
    )
    return NoMembership()


# Use-case builders, passed by routers to Container.run / Container.query.


def build_create_taxonomy(repos: Repositories, services: Services) -> CreateTaxonomyHandler:
    return CreateTaxonomyHandler(repos.taxonomies, repos.versions, services.clock)


def build_update_taxonomy(repos: Repositories, services: Services) -> UpdateTaxonomyHandler:
    return UpdateTaxonomyHandler(
        repos.taxonomies, repos.versions, services.membership, services.clock
    )


def build_open_draft(repos: Repositories, services: Services) -> OpenDraftHandler:
    return OpenDraftHandler(repos.taxonomies, repos.versions, services.clock)


def build_add_term(repos: Repositories, services: Services) -> AddTermHandler:
    return AddTermHandler(repos.versions)


def build_edit_term(repos: Repositories, services: Services) -> EditTermHandler:
    return EditTermHandler(repos.versions)


def build_remove_term(repos: Repositories, services: Services) -> RemoveTermHandler:
    return RemoveTermHandler(repos.versions)


def build_submit_version(repos: Repositories, services: Services) -> SubmitVersionHandler:
    return SubmitVersionHandler(
        repos.taxonomies, repos.versions, services.membership, services.clock
    )


def build_sign_version(repos: Repositories, services: Services) -> SignVersionHandler:
    return SignVersionHandler(repos.versions, services.membership, services.clock)


def build_set_active_version(repos: Repositories, services: Services) -> SetActiveVersionHandler:
    return SetActiveVersionHandler(
        repos.taxonomies, repos.versions, services.membership, services.clock
    )


def build_deprecate_version(repos: Repositories, services: Services) -> DeprecateVersionHandler:
    return DeprecateVersionHandler(
        repos.taxonomies, repos.versions, services.membership, services.clock
    )


def build_get_validation(repos: Repositories) -> GetValidationReader:
    return GetValidationReader(repos.versions)


def build_list_taxonomies(repos: Repositories) -> ListTaxonomiesReader:
    return ListTaxonomiesReader(repos.taxonomies)


def build_get_taxonomy(repos: Repositories) -> GetTaxonomyReader:
    return GetTaxonomyReader(repos.taxonomies)


def build_list_versions(repos: Repositories) -> ListVersionsReader:
    return ListVersionsReader(repos.taxonomies, repos.versions)


def build_get_version_content(repos: Repositories) -> GetVersionContentReader:
    return GetVersionContentReader(repos.versions)


def build_get_active_content(repos: Repositories) -> GetActiveContentReader:
    return GetActiveContentReader(repos.taxonomies, repos.versions)
