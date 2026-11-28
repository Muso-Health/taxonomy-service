"""Composition root: manual dependency injection. The ONLY module importing infrastructure."""

import logging
import os
from collections.abc import Awaitable, Callable
from typing import Self

from apps.api.auth import TokenVerifier
from config.settings import Settings
from taxonomy.infrastructure.acl.dev_personas import DevTokenVerifier
from taxonomy.infrastructure.acl.entra import EntraTokenVerifier
from taxonomy.infrastructure.persistence.engine import build_engine

_AUTH_LOG = logging.getLogger("taxonomy.auth")


async def _nothing() -> None:
    return None


class Container:
    def __init__(
        self,
        token_verifier: TokenVerifier,
        *,
        on_close: Callable[[], Awaitable[None]] = _nothing,
    ) -> None:
        self.token_verifier = token_verifier
        self._on_close = on_close

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        verifier = token_verifier_for(settings)
        engine = build_engine(settings)
        return cls(token_verifier=verifier, on_close=engine.dispose)

    @classmethod
    def in_memory(cls, *, token_verifier: TokenVerifier) -> Self:
        """No database at all: for fast tests and local experiments."""
        return cls(token_verifier=token_verifier)

    async def aclose(self) -> None:
        await self._on_close()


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
