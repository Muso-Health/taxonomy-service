import asyncio
import logging
from collections.abc import Mapping
from typing import Any, Protocol

import jwt
from jwt import PyJWK, PyJWKClient

logger = logging.getLogger(__name__)


class _SigningKeySource(Protocol):
    def get_signing_key_from_jwt(self, token: str) -> PyJWK: ...


class EntraTokenVerifier:
    """Validates Entra ID v2 access tokens issued to a user for this API.

    Accepted: RS256 signed by a key of the tenant's v2 JWKS, `ver` 2.0, the tenant's v2
    issuer, `tid` the tenant, `aud` the bare application (client) id GUID, unexpired, an
    `oid`, and a delegated `scp` naming the required scope. The audience is the GUID only:
    a v2 token always carries it, the `api://` URI appears in v1 tokens, refused anyway.
    An app-only token has `roles` and no `scp`, so it is refused.
    """

    def __init__(
        self,
        *,
        jwks_url: str,
        issuer: str,
        audience: str,
        tenant_id: str,
        required_scope: str,
        jwks_client: _SigningKeySource | None = None,
        leeway_seconds: int = 60,
    ) -> None:
        # Signing keys are cached per instance: they are public, rotate rarely, and fetching
        # them on every request would put Microsoft's endpoint on the hot path.
        self._jwks: _SigningKeySource = jwks_client or PyJWKClient(
            jwks_url, cache_keys=True, lifespan=3600, timeout=5
        )
        self._issuer = issuer
        self._audience = audience
        self._tenant_id = tenant_id
        self._required_scope = required_scope
        self._leeway = leeway_seconds

    async def verify(self, token: str) -> Mapping[str, Any] | None:
        try:
            signing_key = await asyncio.to_thread(self._jwks.get_signing_key_from_jwt, token)
            claims: dict[str, Any] = jwt.decode(
                token,
                signing_key,
                algorithms=["RS256"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.PyJWTError as error:
            logger.info("Rejected bearer token: %s", type(error).__name__)
            return None
        problem = self._claims_problem(claims)
        if problem is not None:
            logger.info("Rejected bearer token: %s", problem)
            return None
        return claims

    def _claims_problem(self, claims: Mapping[str, Any]) -> str | None:
        if claims.get("ver") != "2.0":
            return "not a v2 token"
        if claims.get("tid") != self._tenant_id:
            return "another tenant"
        oid = claims.get("oid")
        if not isinstance(oid, str) or not oid.strip():
            return "no object id"
        scopes = claims.get("scp")
        if not isinstance(scopes, str) or self._required_scope not in scopes.split():
            return "required scope missing"
        return None
