import os
import threading
import time
from urllib.parse import urlparse

import pytest
import uvicorn
from fastapi.testclient import TestClient

os.environ["NEXUS_ENV"] = "test"
os.environ["NEXUS_SECRET_KEY"] = os.environ.get("NEXUS_SECRET_KEY") or "test-secret-key-please-change"
os.environ["NEXUS_ENCRYPTION_KEY"] = "x5DaQwmLviHRS36w6uWVevZSMuIt0eOnJzt7jn68m6A="
os.environ["REDIS_URL"] = os.environ.get("NEXUS_TEST_REDIS_URL") or "redis://localhost:6379/15"
os.environ["NEXUS_ALLOW_MOCK_INTEGRATIONS"] = "true"
os.environ["NEXUS_MOCK_INTEGRATION_URL"] = "http://127.0.0.1:8099"
os.environ["NEXUS_INLINE_WORKER"] = "true"
os.environ["NEXUS_PUBLIC_URL"] = "http://localhost:8000"
# Existing tests sign in with local accounts. Production disables this path.
os.environ["NEXUS_ALLOW_LOCAL_AUTH"] = "true"
for _name in ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_JWKS_URL", "SUPABASE_JWT_ISSUER"):
    os.environ[_name] = ""


def _database_name(url: str) -> str:
    return (urlparse(url).path or "").lstrip("/").split("?")[0]


def _isolated_postgres_test_url(url: str) -> bool:
    return url.startswith("postgresql") and _database_name(url).endswith("_test")


def resolve_test_database_url() -> str:
    """Use an isolated test database. Never reuse the application database."""
    explicit = os.environ.get("NEXUS_TEST_DATABASE_URL")
    if explicit:
        return explicit
    configured = os.environ.get("DATABASE_URL", "")
    # CI supplies DATABASE_URL for the PostgreSQL test service database.
    if _isolated_postgres_test_url(configured):
        return configured
    return "sqlite+pysqlite:///./nexus_test.sqlite3"


# Never reuse a developer application DATABASE_URL. Tests own an isolated database.
os.environ["DATABASE_URL"] = resolve_test_database_url()

from app.config import get_settings

get_settings.cache_clear()

from app import db as db_module
from app.db import Base, reconfigure_engine
from app.main import app
from app.mock_integrations import app as mock_app


def pytest_report_header(config):
    url = os.environ.get("DATABASE_URL", "")
    dialect = "postgresql" if url.startswith("postgresql") else "sqlite"
    name = _database_name(url) if dialect == "postgresql" else "sqlite"
    return f"nexus test database: dialect={dialect} name={name}"


@pytest.fixture(scope="session", autouse=True)
def mock_server():
    config = uvicorn.Config(mock_app, host="127.0.0.1", port=8099, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    yield
    server.should_exit = True


@pytest.fixture()
def client(tmp_path, monkeypatch):
    configured = resolve_test_database_url()
    if configured.startswith("postgresql"):
        url = configured
    else:
        url = f"sqlite+pysqlite:///{tmp_path / 'nexus.sqlite3'}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    reconfigure_engine(url)
    Base.metadata.drop_all(bind=db_module.engine)
    Base.metadata.create_all(bind=db_module.engine)
    from app.main import seed_integrations

    seed_integrations()
    with TestClient(app) as test_client:
        yield test_client
    Base.metadata.drop_all(bind=db_module.engine)


@pytest.fixture()
def auth_client(client):
    response = client.post(
        "/api/auth/register",
        json={"email": "owner@example.com", "password": "correct-horse", "display_name": "Owner"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    workspace_id = response.json()["workspaceId"]
    client.headers.update({"Authorization": f"Bearer {token}"})
    client.workspace_id = workspace_id
    return client
