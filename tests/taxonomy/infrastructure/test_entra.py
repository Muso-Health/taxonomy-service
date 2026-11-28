from typing import Any

import pytest

from taxonomy.infrastructure.acl.entra import EntraTokenVerifier
from tests.support import (
    CLIENT_ID,
    ISSUER,
    OID,
    SCOPE,
    TENANT,
    StaticKeySource,
    sign,
    valid_claims,
)


def verifier(**overrides: Any) -> EntraTokenVerifier:
    options: dict[str, Any] = {
        "jwks_url": "https://unused.example/keys",
        "issuer": ISSUER,
        "audience": CLIENT_ID,
        "tenant_id": TENANT,
        "required_scope": SCOPE,
        "jwks_client": StaticKeySource(),
        "leeway_seconds": 0,
    }
    options.update(overrides)
    return EntraTokenVerifier(**options)


async def test_a_valid_v2_user_token_is_accepted() -> None:
    claims = await verifier().verify(sign(valid_claims()))
    assert claims is not None
    assert claims["oid"] == OID


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://login.microsoftonline.com/other/v2.0"},
        {"aud": "api://" + CLIENT_ID},
        {"aud": "another-client"},
        {"exp": 1},
        {"ver": "1.0"},
        {"tid": "44444444-4444-4444-8444-444444444444"},
        {"oid": ""},
        {"oid": "   "},
        {"scp": "openid profile"},
        {"scp": "access_as_user_extended"},
    ],
    ids=lambda o: next(iter(o)) + "=" + str(next(iter(o.values()))),
)
async def test_a_token_with_a_wrong_claim_is_rejected(overrides: dict[str, Any]) -> None:
    assert await verifier().verify(sign(valid_claims(**overrides))) is None


@pytest.mark.parametrize("missing", ["exp", "iss", "aud", "oid", "scp", "ver", "tid"])
async def test_a_token_missing_a_required_claim_is_rejected(missing: str) -> None:
    claims = valid_claims()
    del claims[missing]
    assert await verifier().verify(sign(claims)) is None


async def test_an_app_only_token_with_roles_and_no_scope_is_rejected() -> None:
    claims = valid_claims(roles=["Taxonomy.Read"])
    del claims["scp"]
    assert await verifier().verify(sign(claims)) is None


async def test_a_token_signed_by_another_key_is_rejected() -> None:
    assert await verifier().verify(sign(valid_claims(), other_key=True)) is None


async def test_a_token_with_another_algorithm_is_rejected() -> None:
    assert await verifier().verify(sign(valid_claims(), alg="RS512")) is None


async def test_garbage_is_rejected() -> None:
    assert await verifier().verify("not-a-jwt") is None
