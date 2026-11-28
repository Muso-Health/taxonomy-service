"""Local development only (TAXONOMY_AUTH_MODE=dev): a FIXED, closed list of personas and the
verifier that accepts their tokens, `dev-persona.<name>`, verbatim. The container wires the
verifier only in dev mode and refuses dev mode on Cloud Run. The oids match the data catalog's
dev personas, so the same local people exist in both services."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "dev-persona."


@dataclass(frozen=True, slots=True)
class DevPersona:
    name: str
    oid: str
    display_name: str
    email: str

    @property
    def token(self) -> str:
        return f"{TOKEN_PREFIX}{self.name}"

    def claims(self) -> Mapping[str, Any]:
        return MappingProxyType(
            {
                "oid": self.oid,
                "name": self.display_name,
                "preferred_username": self.email,
                "email": self.email,
            }
        )


DEV_PERSONAS: tuple[DevPersona, ...] = (
    DevPersona(
        "admin", "d0000000-0000-4000-8000-000000000001", "Aminata Diallo",
        "aminata.diallo@demo.example",
    ),
    DevPersona(
        "editor", "d0000000-0000-4000-8000-000000000002", "Koffi Mensah",
        "koffi.mensah@demo.example",
    ),
    DevPersona(
        "reader", "d0000000-0000-4000-8000-000000000003", "Fatou Sarr",
        "fatou.sarr@demo.example",
    ),
)  # fmt: skip

_BY_NAME = {p.name: p for p in DEV_PERSONAS}
_BY_TOKEN = {p.token: p for p in DEV_PERSONAS}


def persona(name: str) -> DevPersona:
    """The persona of that name; KeyError for any other."""
    return _BY_NAME[name]


class DevTokenVerifier:
    """Accepts exactly the persona tokens (no signature, no expiry: development only) and
    rejects every other token like an invalid one."""

    async def verify(self, token: str) -> Mapping[str, Any] | None:
        found = _BY_TOKEN.get(token)
        if found is None:
            logger.info("Rejected bearer token: not a dev persona token")
            return None
        return found.claims()
