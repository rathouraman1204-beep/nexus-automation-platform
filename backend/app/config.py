import base64
import json
from functools import lru_cache
from typing import List
from urllib.parse import urlparse

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    nexus_env: str = "development"
    nexus_public_url: str = "http://localhost:5173"
    nexus_cors_origins: str = "http://localhost:5173,http://localhost:8080"
    nexus_secret_key: str = "dev-only-change-me"
    nexus_encryption_key: str = ""
    database_url: str = "postgresql+psycopg://nexus:nexus@localhost:5432/nexus"
    nexus_db_pool_size: int = 5
    nexus_db_max_overflow: int = 10
    nexus_log_level: str = "INFO"
    redis_url: str = "redis://localhost:6379/0"
    xai_api_key: str = ""
    xai_base_url: str = "https://api.x.ai/v1"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    google_client_id: str = ""
    google_client_secret: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    slack_client_id: str = ""
    slack_client_secret: str = ""
    notion_client_id: str = ""
    notion_client_secret: str = ""
    discord_client_id: str = ""
    discord_client_secret: str = ""
    nexus_allow_mock_integrations: bool = False
    nexus_mock_integration_url: str = "http://127.0.0.1:8099"
    nexus_inline_worker: bool = True
    access_token_minutes: int = 60 * 12
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    supabase_jwks_url: str = ""
    supabase_jwt_issuer: str = ""
    supabase_jwt_audience: str = "authenticated"
    nexus_allow_local_auth: bool | None = None
    max_payload_bytes: int = 1_000_000
    default_execution_timeout: int = 300
    code_timeout_seconds: int = 5
    nexus_code_runtime: str = "auto"
    nexus_code_image: str = "docker.io/library/python:3.12-slim"

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, value: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix):]
        return value

    @property
    def cors_origin_list(self) -> List[str]:
        return [item.strip().rstrip("/") for item in self.nexus_cors_origins.split(",") if item.strip()]

    def production_config_errors(self) -> list[str]:
        if not self.is_production:
            return []
        from cryptography.fernet import Fernet

        errors: list[str] = []
        if len(self.nexus_secret_key) < 32 or self.nexus_secret_key.startswith("replace-with"):
            errors.append("NEXUS_SECRET_KEY must be a random value of at least 32 characters")
        try:
            Fernet(self.nexus_encryption_key.strip().encode())
        except (ValueError, TypeError):
            errors.append("NEXUS_ENCRYPTION_KEY must be a valid Fernet key")
        if self.nexus_allow_mock_integrations:
            errors.append("NEXUS_ALLOW_MOCK_INTEGRATIONS must be false in production")
        if self.nexus_inline_worker:
            errors.append("NEXUS_INLINE_WORKER must be false in production")

        database = urlparse(self.database_url)
        if not database.scheme.startswith("postgresql"):
            errors.append("DATABASE_URL must be a PostgreSQL URL")
        else:
            host = database.hostname or ""
            if host in {"localhost", "127.0.0.1", ""}:
                errors.append("DATABASE_URL must point at the hosted PostgreSQL database")
            if database.port == 6543:
                errors.append("DATABASE_URL must use the session pooler or direct connection on port 5432")
            if "sslmode=require" not in database.query and "sslmode=verify" not in database.query:
                errors.append("DATABASE_URL must include sslmode=require or sslmode=verify-full")
        if not self.redis_url.startswith(("redis://", "rediss://")):
            errors.append("REDIS_URL must be a redis:// or rediss:// URL")

        origins = self.cors_origin_list
        if not origins:
            errors.append("NEXUS_CORS_ORIGINS is required")
        for origin in origins:
            if not _is_https_origin(origin):
                errors.append("NEXUS_CORS_ORIGINS entries must be exact https origins")
                break
        if not _is_https_origin(self.nexus_public_url.rstrip("/")):
            errors.append("NEXUS_PUBLIC_URL must be an https origin")
        return errors

    @field_validator("nexus_allow_local_auth", mode="before")
    @classmethod
    def _blank_is_unset(cls, value):
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def is_production(self) -> bool:
        return self.nexus_env.strip().lower() == "production"

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url.strip())

    @property
    def local_auth_enabled(self) -> bool:
        if self.is_production or self.nexus_env.strip().lower() not in LOCAL_AUTH_ENVIRONMENTS:
            return False
        return self.nexus_allow_local_auth is True

    def auth_config_errors(self) -> list[str]:
        errors: list[str] = []
        environment = self.nexus_env.strip().lower()
        if environment not in LOCAL_AUTH_ENVIRONMENTS | {"production"}:
            errors.append("NEXUS_ENV must be development, local, test, or production")
        if self.is_production:
            if not self.supabase_enabled:
                errors.append("SUPABASE_URL is required in production")
            if self.nexus_allow_local_auth:
                errors.append("NEXUS_ALLOW_LOCAL_AUTH cannot be enabled in production")

        url = self.supabase_url.strip().rstrip("/")
        key = self.supabase_publishable_key.strip()
        issuer = self.supabase_jwt_issuer.strip().rstrip("/")
        jwks = self.supabase_jwks_url.strip()
        if not url:
            if key or issuer or jwks:
                errors.append("SUPABASE_URL is required when other Supabase settings are present")
            if not self.local_auth_enabled and not self.is_production:
                errors.append("No authentication method is enabled. Configure SUPABASE_URL or set NEXUS_ALLOW_LOCAL_AUTH=true")
            return errors

        parsed = urlparse(url)
        loopback = parsed.hostname in {"localhost", "127.0.0.1"} and not self.is_production
        if parsed.scheme != "https" and not (loopback and parsed.scheme == "http"):
            errors.append("SUPABASE_URL must use https")
        if not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            errors.append("SUPABASE_URL must be a project origin such as https://project.supabase.co")
        if not key:
            errors.append("SUPABASE_PUBLISHABLE_KEY is required with SUPABASE_URL")
        elif not is_publishable_key(key):
            errors.append("SUPABASE_PUBLISHABLE_KEY must be a publishable or anon key")
        expected_issuer = f"{url}/auth/v1"
        if issuer and issuer != expected_issuer:
            errors.append("SUPABASE_JWT_ISSUER must equal SUPABASE_URL/auth/v1")
        if jwks and jwks != f"{expected_issuer}/.well-known/jwks.json":
            errors.append("SUPABASE_JWKS_URL must equal SUPABASE_URL/auth/v1/.well-known/jwks.json")
        if self.supabase_jwt_audience != "authenticated":
            errors.append("SUPABASE_JWT_AUDIENCE must be authenticated")
        return errors


LOCAL_AUTH_ENVIRONMENTS = {"development", "local", "test"}


def _is_https_origin(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.hostname) and "*" not in value and not (parsed.path or parsed.query or parsed.fragment)


def is_publishable_key(key: str) -> bool:
    if key.startswith("sb_publishable_"):
        return len(key) > len("sb_publishable_")
    parts = key.split(".")
    if len(parts) != 3:
        return False
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, TypeError):
        return False
    return isinstance(payload, dict) and payload.get("role") == "anon"


@lru_cache
def get_settings() -> Settings:
    return Settings()
