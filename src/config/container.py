"""Composition root: manual dependency injection. The ONLY module importing infrastructure.

Every use case goes through one of two entry points, so routers never open transactions:

    await container.run(build_add_term, command)      # a write: one transaction
    await container.query(build_get_taxonomy, request)  # a read: one read-only snapshot
"""

import logging
import os
from collections.abc import Awaitable, Callable
from typing import Self

from apps.api.auth import TokenVerifier
from config.settings import Settings
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.persistence import Persistence, Repositories
from taxonomy.application.queries import (
    GetActiveContentReader,
    GetTaxonomyReader,
    GetVersionContentReader,
    ListTaxonomiesReader,
    ListVersionsReader,
)
from taxonomy.application.taxonomies import CreateTaxonomyHandler, OpenDraftHandler
from taxonomy.application.terms import AddTermHandler, EditTermHandler, RemoveTermHandler
from taxonomy.infrastructure.acl.dev_personas import DevTokenVerifier
from taxonomy.infrastructure.acl.entra import EntraTokenVerifier
from taxonomy.infrastructure.memory.persistence import InMemoryPersistence
from taxonomy.infrastructure.persistence.engine import build_engine
from taxonomy.infrastructure.persistence.persistence import PostgresPersistence
from taxonomy.infrastructure.time.system_clock import SystemClock

_AUTH_LOG = logging.getLogger("taxonomy.auth")

type WriteBuilder[C, R] = Callable[[Repositories, Clock], Callable[[C], Awaitable[R]]]
type ReadBuilder[P, R] = Callable[[Repositories], Callable[[P], Awaitable[R]]]


class Container:
    def __init__(
        self,
        token_verifier: TokenVerifier,
        persistence: Persistence,
        *,
        clock: Clock | None = None,
    ) -> None:
        self.token_verifier = token_verifier
        self.persistence = persistence
        self.clock: Clock = clock or SystemClock()

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        verifier = token_verifier_for(settings)
        persistence = PostgresPersistence(
            build_engine(settings),
            readiness_timeout_seconds=settings.db_readiness_timeout_seconds,
        )
        return cls(token_verifier=verifier, persistence=persistence)

    @classmethod
    def in_memory(cls, *, token_verifier: TokenVerifier, clock: Clock | None = None) -> Self:
        """No database at all: for fast tests and local experiments."""
        return cls(token_verifier=token_verifier, persistence=InMemoryPersistence(), clock=clock)

    async def run[C, R](self, build: WriteBuilder[C, R], command: C) -> R:
        async with self.persistence.writing() as repos:
            return await build(repos, self.clock)(command)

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


# Use-case builders, passed by routers to Container.run / Container.query.


def build_create_taxonomy(repos: Repositories, clock: Clock) -> CreateTaxonomyHandler:
    return CreateTaxonomyHandler(repos.taxonomies, repos.versions, clock)


def build_open_draft(repos: Repositories, clock: Clock) -> OpenDraftHandler:
    return OpenDraftHandler(repos.taxonomies, repos.versions, clock)


def build_add_term(repos: Repositories, clock: Clock) -> AddTermHandler:
    return AddTermHandler(repos.versions)


def build_edit_term(repos: Repositories, clock: Clock) -> EditTermHandler:
    return EditTermHandler(repos.versions)


def build_remove_term(repos: Repositories, clock: Clock) -> RemoveTermHandler:
    return RemoveTermHandler(repos.versions)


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
