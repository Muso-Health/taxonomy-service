from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from taxonomy.domain.errors import InvalidValue
from taxonomy.domain.model.values import country_codes, required_text

CONTENT_OWNER = "content_owner"
ROLES = frozenset({CONTENT_OWNER})


@dataclass(frozen=True, slots=True)
class Signature:
    """`signer_display_name`: the signer's name when signing, for display only (the oid is
    the identity); None when unknown, as for signatures recorded before names were kept."""

    signer_oid: str
    signed_at: datetime
    signer_display_name: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "signer_oid", required_text(self.signer_oid, "a signer"))
        name = (self.signer_display_name or "").strip()
        object.__setattr__(self, "signer_display_name", name or None)


@dataclass(frozen=True, slots=True)
class ValidationStage:
    """The single validation stage of a submitted version (role content_owner). The team,
    countries and required signatures are SNAPSHOTS of the taxonomy at submission: later
    changes to the taxonomy do not move them. Signatures in signing order, one per signer."""

    id: UUID
    role: str
    team_id: UUID
    countries: frozenset[str]
    required_signatures: int
    opened_at: datetime
    signatures: tuple[Signature, ...] = ()

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise InvalidValue(f"unknown validation role {self.role!r}")
        if self.required_signatures < 1:
            raise InvalidValue("a stage requires at least one signature")
        object.__setattr__(self, "countries", country_codes(self.countries))
        object.__setattr__(self, "signatures", tuple(self.signatures))
        signers = [s.signer_oid for s in self.signatures]
        if len(set(signers)) != len(signers):
            raise InvalidValue("a user signs a stage at most once")

    @property
    def is_complete(self) -> bool:
        return len(self.signatures) >= self.required_signatures

    def signed_by(self, oid: str) -> bool:
        return any(s.signer_oid == oid for s in self.signatures)

    def with_signature(self, signature: Signature) -> "ValidationStage":
        return replace(self, signatures=(*self.signatures, signature))
