from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ENTRA_AUTHORITY = "https://login.microsoftonline.com"

AuthMode = Literal["entra", "dev"]
MembershipProvider = Literal["catalog", "dev"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXONOMY_", env_file=".env", extra="ignore")

    # Local and tests: postgresql+asyncpg://user:password@host:port/database.
    database_url: str | None = None
    # Cloud Run: the Cloud SQL instance connection name (project:region:instance). When set,
    # the Cloud SQL Python Connector is used (with db_name, db_user, db_password) and
    # database_url is ignored.
    cloudsql_instance: str | None = Field(
        default=None, pattern=r"^([^:\s]+:)?[^:\s]+:[^:\s]+:[^:\s]+$"
    )
    db_name: str | None = None
    db_user: str | None = None
    db_password: SecretStr | None = None
    db_ip_type: Literal["public", "private", "psc"] = "public"
    db_pool_size: int = Field(default=2, ge=1, le=10)
    db_max_overflow: int = Field(default=3, ge=0, le=10)
    db_readiness_timeout_seconds: float = Field(default=2.0, gt=0)

    # "dev" accepts the fixed dev-persona tokens instead of Entra tokens: local development
    # only, refused on Cloud Run. Entra settings are not required then.
    auth_mode: AuthMode = "entra"

    entra_tenant_id: str = ""
    # This service's own application (client) id: the audience of the tokens it accepts.
    entra_client_id: str = ""
    entra_issuer: str | None = None
    # The delegated scope every user token must carry in `scp` (exposed by this API app).
    entra_required_scope: str = Field(default="access_as_user", pattern=r"^\S+$")

    # Team membership: "catalog" asks the data catalog's coverage endpoint with a service
    # account key; "dev" is the in-memory fake (the admin and editor personas cover every
    # team), refused on Cloud Run. Unset: "dev" in dev auth mode, "catalog" otherwise.
    membership_provider: MembershipProvider | None = None
    # The catalog API's base URL, e.g. https://catalog.example.org (no trailing slash).
    catalog_url: str = ""
    # The X-API-Key of the taxonomy service's catalog service account.
    catalog_service_key: SecretStr | None = None
    catalog_timeout_seconds: float = Field(default=5.0, gt=0)

    # The X-Api-Key backend consumers send on the /service reads (a secret; no default).
    # Unset or blank: every /service read is refused.
    service_read_key: SecretStr | None = None

    # The browser origins allowed to call the API (CORS), comma-separated exact origins
    # (scheme://host[:port]), e.g. the catalog's front. Empty: no CORS (no browser origin).
    cors_allowed_origins: Annotated[tuple[str, ...], NoDecode] = ()

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _origins(cls, value: object) -> object:
        items = value.split(",") if isinstance(value, str) else value
        if not isinstance(items, (list, tuple)):
            return items
        origins = []
        for item in items:
            origin = str(item).strip().rstrip("/")
            if not origin:
                continue
            parts = urlsplit(origin)
            if (
                parts.scheme not in ("http", "https")
                or not parts.netloc
                or parts.path
                or parts.query
                or parts.fragment
            ):
                raise ValueError(
                    f"TAXONOMY_CORS_ALLOWED_ORIGINS: {origin!r} is not an origin scheme://host[:port]"
                )
            origins.append(origin)
        return tuple(origins)

    @field_validator("catalog_url")
    @classmethod
    def _http_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value:
            parts = urlsplit(value)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise ValueError("TAXONOMY_CATALOG_URL must be an http(s) URL")
        return value

    @property
    def effective_membership_provider(self) -> MembershipProvider:
        if self.membership_provider is not None:
            return self.membership_provider
        return "dev" if self.auth_mode == "dev" else "catalog"

    @property
    def expected_issuer(self) -> str:
        return self.entra_issuer or f"{_ENTRA_AUTHORITY}/{self.entra_tenant_id}/v2.0"

    @property
    def entra_jwks_url(self) -> str:
        return f"{_ENTRA_AUTHORITY}/{self.entra_tenant_id}/discovery/v2.0/keys"
