import json
import logging
import threading
import time
from pathlib import Path
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from app import db as db_module
from app import deploy, queue, worker
from app.config import Settings, get_settings
from app.logging_setup import JsonFormatter
from app.models import WorkflowExecution
from tests.test_rls import MIGRATION, rls_engine  # noqa: F401


def _production(**values):
    base = {
        "nexus_env": "production",
        "nexus_secret_key": "s" * 44,
        "nexus_encryption_key": Fernet.generate_key().decode(),
        "database_url": "postgresql://postgres.ref:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require",
        "redis_url": "redis://red-example:6379",
        "nexus_cors_origins": "https://preview.example.com",
        "nexus_public_url": "https://nexus-api.onrender.com",
        "nexus_allow_mock_integrations": False,
        "nexus_inline_worker": False,
        "nexus_allow_local_auth": False,
        "supabase_url": "https://ref.supabase.co",
        "supabase_publishable_key": "sb_publishable_abc",
        "supabase_jwks_url": "",
        "supabase_jwt_issuer": "",
    }
    base.update(values)
    return Settings(_env_file=None, **base)


def test_production_configuration_is_validated():
    good = _production()
    assert good.production_config_errors() == []
    assert good.auth_config_errors() == []
    assert good.database_url.startswith("postgresql+psycopg://")
    for values in (
        {"nexus_secret_key": "short"},
        {"nexus_encryption_key": "not-a-fernet-key"},
        {"nexus_allow_mock_integrations": True},
        {"nexus_inline_worker": True},
        {"database_url": "postgresql://u:p@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"},
        {"database_url": "postgresql://u:p@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"},
        {"nexus_cors_origins": "*"},
        {"nexus_cors_origins": "http://localhost:5173"},
        {"nexus_public_url": "http://localhost:5173"},
    ):
        assert _production(**values).production_config_errors(), values


def test_render_blueprint_keeps_secrets_out_of_git():
    blueprint = (Path(__file__).resolve().parents[2] / "render.yaml").read_text()
    assert "databases:" not in blueprint
    for key in ("DATABASE_URL", "NEXUS_ENCRYPTION_KEY", "NEXUS_CORS_ORIGINS"):
        assert f"- key: {key}\n        sync: false" in blueprint
        assert f"envVarKey: {key}" in blueprint
    assert "healthCheckPath: /api/ready" in blueprint


def test_migration_procedure_is_repeatable_and_verified(rls_engine, monkeypatch):
    monkeypatch.setattr(db_module, "engine", rls_engine)
    url = rls_engine.url.render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    try:
        assert deploy.migrate(MIGRATION) == []
        assert deploy.migrate(MIGRATION) == []
        with rls_engine.begin() as connection:
            connection.execute(text("GRANT SELECT ON public.credentials TO authenticated"))
        assert "authenticated can read credentials" in deploy.database_errors(rls_engine)
        with rls_engine.begin() as connection:
            connection.execute(text("REVOKE SELECT ON public.credentials FROM authenticated"))
            connection.execute(text("DROP POLICY nexus_workspace_scope ON public.workflows"))
        assert "Missing NEXUS RLS policy on workflows" in deploy.database_errors(rls_engine)
    finally:
        get_settings.cache_clear()


def test_preflight_refuses_conflicting_tables(rls_engine):
    with rls_engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))
    errors = deploy.preflight_errors(rls_engine)
    assert errors and "conflict" in errors[0]


def test_cors_allows_only_configured_origins(client):
    origin = get_settings().cors_origin_list[0]
    headers = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    allowed = client.options("/api/auth/me", headers={"Origin": origin, **headers})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == origin
    denied = client.options("/api/auth/me", headers={"Origin": "https://evil.example", **headers})
    assert "access-control-allow-origin" not in denied.headers


def test_readiness_reports_dependency_failures(client, monkeypatch):
    from app.api import system

    monkeypatch.setattr(system, "redis_ok", lambda: True)
    assert client.get("/api/ready").status_code == 200
    monkeypatch.setattr(system, "redis_ok", lambda: False)
    assert client.get("/api/ready").status_code == 503


def test_worker_consumes_queued_execution_and_stops_cleanly(auth_client, monkeypatch):
    if not queue.redis_ok():
        pytest.skip("Worker loop requires Redis")
    redis = queue._client()
    redis.delete(queue.QUEUE_KEY, queue.WORKER_LOCK_KEY)
    monkeypatch.setenv("NEXUS_INLINE_WORKER", "false")
    get_settings.cache_clear()
    stop = threading.Event()
    thread = threading.Thread(target=worker.run, args=(stop,), daemon=True)
    try:
        workflow = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Queued"}).json()
        run = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow['id']}/run", json={"test": True}).json()
        assert run["status"] == "queued"
        thread.start()
        deadline = time.monotonic() + 20
        status = "queued"
        while time.monotonic() < deadline and status in {"queued", "running"}:
            time.sleep(0.2)
            detail = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/executions/{run['id']}").json()
            status = detail["status"]
        assert status == "succeeded"
        assert detail["logs"]
        assert queue.worker_alive()
        assert not queue.acquire_worker_lock("second-worker")
    finally:
        stop.set()
        if thread.is_alive():
            thread.join(10)
        get_settings.cache_clear()
    assert not thread.is_alive()
    assert redis.get(queue.WORKER_LOCK_KEY) is None


def test_stranded_executions_are_requeued(auth_client):
    if not queue.redis_ok():
        pytest.skip("Worker recovery requires Redis")
    queue._client().delete(queue.QUEUE_KEY)
    workflow = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Stranded"}).json()
    db = db_module.SessionLocal()
    try:
        execution = WorkflowExecution(
            workspace_id=UUID(auth_client.workspace_id), workflow_id=UUID(workflow["id"]),
            workflow_version_id=UUID(workflow["draftVersionId"]), trigger_type="manual", status="queued", input={},
        )
        db.add(execution)
        db.commit()
        execution_id = str(execution.id)
    finally:
        db.close()
    assert worker.requeue_stranded_executions(older_than_seconds=0) == 1
    assert queue.dequeue(timeout=1)["execution_id"] == execution_id


def test_logs_are_json_and_redacted():
    record = logging.LogRecord("nexus", logging.INFO, __file__, 1, "header Bearer abc.def", None, None)
    payload = json.loads(JsonFormatter("api").format(record))
    assert payload["service"] == "api"
    assert "abc.def" not in payload["message"]
