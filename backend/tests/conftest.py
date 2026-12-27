import os
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

os.environ.setdefault("NEXUS_ENV", "test")
os.environ.setdefault("NEXUS_SECRET_KEY", "test-secret-key-please-change")
os.environ.setdefault("NEXUS_ENCRYPTION_KEY", "x5DaQwmLviHRS36w6uWVevZSMuIt0eOnJzt7jn68m6A=")
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./nexus_test.sqlite3")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("NEXUS_ALLOW_MOCK_INTEGRATIONS", "true")
os.environ.setdefault("NEXUS_MOCK_INTEGRATION_URL", "http://127.0.0.1:8099")
os.environ.setdefault("NEXUS_INLINE_WORKER", "true")
os.environ.setdefault("NEXUS_PUBLIC_URL", "http://localhost:8000")

from app.config import get_settings

get_settings.cache_clear()

from app import db as db_module
from app.db import Base, reconfigure_engine
from app.main import app
from app.mock_integrations import app as mock_app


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
    configured = os.environ.get("NEXUS_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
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
