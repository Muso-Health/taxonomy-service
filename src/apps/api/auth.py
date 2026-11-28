from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class TokenVerifier(Protocol):
    async def verify(self, token: str) -> Mapping[str, Any] | None:
        """Return the verified claims, or None if the token is not acceptable."""
        ...


@dataclass(frozen=True, slots=True)
class Actor:
    """The caller. `id` is the Entra object id (oid), the caller's identity everywhere."""

    id: str
    display_name: str | None


def _first_text(claims: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = claims.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def actor_from_claims(claims: Mapping[str, Any]) -> Actor | None:
    oid = claims.get("oid")
    if not isinstance(oid, str) or not oid.strip():
        return None
    return Actor(id=oid, display_name=_first_text(claims, "name", "preferred_username", "email"))
