import hmac
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class TokenVerifier(Protocol):
    async def verify(self, token: str) -> Mapping[str, Any] | None:
        """Return the verified claims, or None if the token is not acceptable."""
        ...


@dataclass(frozen=True, slots=True)
class Actor:
    """The caller. `id` is the Entra object id (oid), the caller's identity everywhere.
    `display_name`: the token's `name`, else its `preferred_username`, else None."""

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
    return Actor(id=oid, display_name=_first_text(claims, "name", "preferred_username"))


class ServiceKey:
    """The read key of the /service routes (backend consumers), compared in constant time.
    No key configured (None or blank): nothing matches."""

    __slots__ = ("_expected",)

    def __init__(self, expected: str | None) -> None:
        key = (expected or "").strip()
        self._expected = key.encode() if key else None

    def matches(self, presented: str | None) -> bool:
        if self._expected is None or not presented:
            return False
        return hmac.compare_digest(presented.encode(), self._expected)

    def __repr__(self) -> str:
        return f"ServiceKey(configured={self._expected is not None})"
