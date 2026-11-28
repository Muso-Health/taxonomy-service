from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENTRA_AUTHORITY = "https://login.microsoftonline.com"

AuthMode = Literal["entra", "dev"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXONOMY_", env_file=".env", extra="ignore")

    # postgresql+asyncpg://user:password@host:port/database
    database_url: str | None = None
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

    @property
    def expected_issuer(self) -> str:
        return self.entra_issuer or f"{_ENTRA_AUTHORITY}/{self.entra_tenant_id}/v2.0"

    @property
    def entra_jwks_url(self) -> str:
        return f"{_ENTRA_AUTHORITY}/{self.entra_tenant_id}/discovery/v2.0/keys"
