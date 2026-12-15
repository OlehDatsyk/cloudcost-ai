"""Application settings, loaded from environment variables (and an optional .env file).

Nothing here is a secret by default: every key, password and token comes from the environment.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Refused when APP_ENV=production (see _checks).
DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"  # noqa: S105

AIProviderName = Literal["auto", "none", "openai", "anthropic", "gemini"]


DEV_DATABASE_URL = "postgresql+psycopg://cloudcost:cloudcost@127.0.0.1:5467/cloudcost"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "CloudCost AI"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    run_migrations_on_start: bool = False

    # Database
    database_url: str = DEV_DATABASE_URL
    # Optional PostgreSQL schema for all CloudCost tables. Lets CloudCost share a database with another app
    # (e.g. a single free Render PostgreSQL) without any table clashing. Empty = the database's default schema.
    db_schema: str | None = None
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # Auth
    jwt_secret_key: str = DEV_JWT_SECRET
    # Key for encrypting cloud credentials at rest. Any string; a Fernet key is derived from it with HKDF.
    # Rotate with "new,old". When unset, a key derived from JWT_SECRET_KEY is used (development only:
    # production refuses to start without it).
    secrets_encryption_key: str | None = None
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    registration_enabled: bool = True
    cookie_secure: bool | None = None

    # URLs / CORS
    frontend_url: str = "http://localhost:5173"
    backend_url: str = "http://localhost:8000"
    cors_origins: str = ""
    frontend_dist: str | None = None
    render_external_url: str | None = None

    # ---- Billing imports ----
    # inline: parse inside the upload request; background: parse in a worker thread of the web process and
    # let the client poll the import status. Render's free plan has no separate worker service.
    import_processing: Literal["inline", "background"] = "background"
    max_import_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=1024 * 1024 * 1024)
    # gzip uploads are decompressed up to this size (decompression-bomb guard)
    max_import_uncompressed_bytes: int = Field(default=200 * 1024 * 1024, ge=1024)
    max_import_rows: int = Field(default=500_000, ge=10, le=10_000_000)
    max_import_errors_kept: int = Field(default=200, ge=1, le=10_000)
    max_concurrent_imports: int = Field(default=2, ge=1, le=16)
    import_chunk_rows: int = Field(default=2000, ge=100, le=50_000)
    imports_per_hour_per_workspace: int = Field(default=30, ge=1)

    # ---- Cloud provider APIs ----
    provider_timeout_seconds: float = 30.0
    provider_max_retries: int = Field(default=3, ge=0, le=10)
    provider_max_pages: int = Field(default=200, ge=1, le=10_000)
    provider_max_sync_days: int = Field(default=93, ge=1, le=400)
    syncs_per_hour_per_workspace: int = Field(default=10, ge=1)
    # BigQuery bills by bytes scanned: refuse queries that would scan more than this.
    gcp_maximum_bytes_billed: int = Field(default=5 * 1024**3, ge=10 * 1024**2)

    # ---- Analytics ----
    anomaly_min_history_days: int = Field(default=14, ge=7, le=120)
    anomaly_z_threshold: float = Field(default=3.5, ge=2.0, le=20.0)
    anomaly_min_pct_change: float = Field(default=20.0, ge=0.0, le=1000.0)
    forecast_history_days: int = Field(default=90, ge=14, le=730)

    # AI. "auto" uses the first provider with a key; "none" disables AI (rule-based features still work).
    ai_provider: AIProviderName = "auto"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4.1-mini"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5-5"
    # Server-side refusal fallback: if the model declines, the API retries on a fallback model in the same call.
    anthropic_refusal_fallback: bool = True
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    ai_timeout_seconds: float = 90.0
    ai_max_retries: int = 2
    ai_max_output_tokens: int = 4000
    ai_max_input_chars: int = 20_000
    ai_requests_per_day_per_workspace: int = 30

    max_members_per_workspace: int = 25
    max_cloud_accounts_per_workspace: int = 20
    max_budgets_per_workspace: int = 100

    rate_limit_enabled: bool = True

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, value: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @field_validator("db_schema")
    @classmethod
    def _check_schema(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value:
            return None
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value) or value.startswith("pg_"):
            raise ValueError("DB_SCHEMA must be a lowercase PostgreSQL identifier (letters, digits, _)")
        return value

    def db_connect_args(self) -> dict[str, str]:
        """psycopg connection arguments: every connection works inside DB_SCHEMA when it is set."""
        return {"options": f"-csearch_path={self.db_schema}"} if self.db_schema else {}

    @model_validator(mode="after")
    def _render_defaults(self) -> Settings:
        if self.render_external_url:
            url = self.render_external_url.rstrip("/")
            if "frontend_url" not in self.model_fields_set:
                self.frontend_url = url
            if "backend_url" not in self.model_fields_set:
                self.backend_url = url
        return self

    @model_validator(mode="after")
    def _checks(self) -> Settings:
        if self.app_env == "production":
            if self.database_url == DEV_DATABASE_URL or not self.database_url.strip():
                raise ValueError(
                    "DATABASE_URL must be set in production (the PostgreSQL connection string, e.g. from Render or Neon)"
                )
            if self.jwt_secret_key == DEV_JWT_SECRET or len(self.jwt_secret_key) < 32:
                raise ValueError("JWT_SECRET_KEY must be set to a random value of at least 32 characters")
            if not (self.secrets_encryption_key or "").strip():
                raise ValueError(
                    "SECRETS_ENCRYPTION_KEY must be set in production (it encrypts stored cloud credentials)"
                )
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production or self.backend_url.startswith("https://")

    @property
    def allowed_origins(self) -> list[str]:
        origins = {self.frontend_url.rstrip("/")}
        origins.update(o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip())
        return sorted(o for o in origins if o)


@lru_cache
def get_settings() -> Settings:
    return Settings()
