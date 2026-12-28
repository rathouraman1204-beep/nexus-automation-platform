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

    @property
    def cors_origin_list(self) -> List[str]:
        return [item.strip() for item in self.nexus_cors_origins.split(",") if item.strip()]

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
        if self.nexus_allow_local_auth is not None:
            return self.nexus_allow_local_auth
        return not self.supabase_enabled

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
                errors.append("No authentication method is enabled")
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
