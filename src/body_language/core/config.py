"""Bootstrap configuration loaded from environment variables or .env file."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class BootstrapSettings(BaseSettings):
    """Minimal bootstrap settings; runtime tunables live in PostgreSQL `tunables` table."""

    model_config = SettingsConfigDict(
        env_prefix="BLUELABS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(
        default="postgresql+asyncpg://bluelabs:bluelabs@127.0.0.1:5432/body_language",
        description="Async SQLAlchemy PostgreSQL + TimescaleDB + PostGIS DSN",
    )
    master_key: str = Field(
        ...,
        description="32-byte URL-safe base64 Fernet master key for encrypting the database Key Vault",
    )
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=7996, ge=1, le=65535)
    dexcom_username: str | None = None
    dexcom_password: str | None = None
    dexcom_region: str = "us"
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str = "https://bodylanguage.blue-labs.org/auth/google/callback"
    auth_allowed_emails: str = "david.ford@blue-labs.org,david@blue-labs.org"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-4-neon"
    fake_idp: bool = False


@lru_cache(maxsize=1)
def get_bootstrap_settings() -> BootstrapSettings:
    """Returns cached bootstrap settings."""
    return BootstrapSettings()
