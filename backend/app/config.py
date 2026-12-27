from functools import lru_cache
from typing import List

from pydantic import Field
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
    nexus_allow_local_auth: bool = True
    max_payload_bytes: int = 1_000_000
    default_execution_timeout: int = 300
    code_timeout_seconds: int = 5
    nexus_code_runtime: str = "auto"
    nexus_code_image: str = "docker.io/library/python:3.12-slim"

    @property
    def cors_origin_list(self) -> List[str]:
        return [item.strip() for item in self.nexus_cors_origins.split(",") if item.strip()]

    @property
    def is_production(self) -> bool:
        return self.nexus_env.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
