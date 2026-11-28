"""Helpers shared by the test tiers: Entra-like RS256 tokens signed by a test key."""

import time
from collections.abc import Mapping
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWK

TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT_ID = "22222222-2222-4222-8222-222222222222"
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"
SCOPE = "access_as_user"
OID = "33333333-3333-4333-8333-333333333333"

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def valid_claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "exp": now + 600,
        "iat": now,
        "nbf": now,
        "ver": "2.0",
        "tid": TENANT,
        "oid": OID,
        "scp": f"openid {SCOPE}",
        "name": "Test User",
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def sign(claims: Mapping[str, Any], *, other_key: bool = False, alg: str = "RS256") -> str:
    key = _OTHER_KEY if other_key else _KEY
    return jwt.encode(dict(claims), key, algorithm=alg, headers={"kid": "test-key"})


class StaticKeySource:
    """Stands in for the JWKS client: always the test public key."""

    def get_signing_key_from_jwt(self, token: str) -> PyJWK:
        public = _KEY.public_key()
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(public, as_dict=True)
        return PyJWK({**jwk, "kid": "test-key", "alg": "RS256", "use": "sig"})


def bearer(oid: str = OID) -> dict[str, str]:
    """Headers authenticating as `oid` (a long-lived token signed by the test key)."""
    return {"Authorization": f"Bearer {sign(valid_claims(oid=oid, exp=4_102_444_800))}"}
