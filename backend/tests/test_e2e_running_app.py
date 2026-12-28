"""End-to-end tests against a live NEXUS API process.

These tests talk to a real HTTP server. The mock integration server is used for
outbound HTTP. Mock responses are not live vendor calls.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait(url: str, process: subprocess.Popen | None = None) -> None:
    for _ in range(80):
        if process is not None and process.poll() is not None:
            output = process.stdout.read().decode(errors="replace") if process.stdout else ""
            raise RuntimeError(f"Server exited before becoming healthy: {output[-2000:]}")
        try:
            response = httpx.get(url, timeout=2)
            if response.status_code < 500:
                return
        except Exception:
            pass
        time.sleep(0.25)
    output = ""
    if process is not None and process.stdout:
        process.terminate()
        output = process.stdout.read().decode(errors="replace")
    raise RuntimeError(f"Server did not start: {url}\n{output[-2000:]}")


@pytest.fixture(scope="module")
def live_api(tmp_path_factory):
    port = _free_port()
    db_path = tmp_path_factory.mktemp("e2e") / "nexus.sqlite3"
    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(ROOT),
            "NEXUS_ENV": "test",
            "NEXUS_ALLOW_LOCAL_AUTH": "true",
            "NEXUS_SECRET_KEY": "e2e-secret-key",
            "NEXUS_ENCRYPTION_KEY": "x5DaQwmLviHRS36w6uWVevZSMuIt0eOnJzt7jn68m6A=",
            "DATABASE_URL": f"sqlite+pysqlite:///{db_path}",
            "REDIS_URL": "redis://localhost:6379/14",
            "NEXUS_ALLOW_MOCK_INTEGRATIONS": "true",
            "NEXUS_MOCK_INTEGRATION_URL": "http://127.0.0.1:8099",
            "NEXUS_INLINE_WORKER": "true",
            "NEXUS_PUBLIC_URL": f"http://127.0.0.1:{port}",
        }
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        _wait(f"http://127.0.0.1:{port}/api/health", process)
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        process.wait(timeout=5)


def _auth(base: str) -> tuple[str, str]:
    response = httpx.post(
        f"{base}/api/auth/register",
        json={"email": f"e2e-{time.time_ns()}@example.com", "password": "correct-horse", "display_name": "E2E"},
        timeout=10,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return body["token"], body["workspaceId"]


def test_running_app_manual_transform_condition_http_result(live_api):
    token, workspace_id = _auth(live_api)
    headers = {"Authorization": f"Bearer {token}"}
    definition = {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "E2E manual path",
        "nodes": [
            {"id": "t", "type": "trigger.manual", "name": "Manual Trigger", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "s", "type": "transform.set", "name": "Transform Data", "position": {"x": 200, "y": 0}, "parameters": {"values": {"amount": 12}, "keepInput": True}},
            {"id": "c", "type": "logic.if", "name": "Condition", "position": {"x": 400, "y": 0}, "parameters": {"field": "amount", "operator": "gt", "value": 10}},
            {"id": "h", "type": "http.request", "name": "HTTP Request", "position": {"x": 600, "y": 0}, "parameters": {"method": "GET", "url": "http://127.0.0.1:8099/generic/health"}},
            {"id": "o", "type": "util.output", "name": "Execution Result", "position": {"x": 800, "y": 0}, "parameters": {"label": "done"}},
        ],
        "connections": [
            {"id": "c1", "source": "t", "target": "s"},
            {"id": "c2", "source": "s", "target": "c"},
            {"id": "c3", "source": "c", "target": "h", "sourceHandle": "true"},
            {"id": "c4", "source": "h", "target": "o"},
        ],
        "settings": {},
    }
    created = httpx.post(f"{live_api}/api/workspaces/{workspace_id}/workflows", headers=headers, json={"name": "E2E manual path", "definition": definition}, timeout=10)
    assert created.status_code == 200, created.text
    run = httpx.post(
        f"{live_api}/api/workspaces/{workspace_id}/workflows/{created.json()['id']}/run",
        headers=headers,
        json={"test": True, "input": {"source": "e2e"}},
        timeout=20,
    )
    assert run.status_code == 200, run.text
    assert run.json()["status"] == "succeeded", run.json()
    detail = httpx.get(f"{live_api}/api/workspaces/{workspace_id}/executions/{run.json()['id']}", headers=headers, timeout=10)
    statuses = {node["nodeKey"]: node["status"] for node in detail.json()["nodes"]}
    assert statuses == {"t": "succeeded", "s": "succeeded", "c": "succeeded", "h": "succeeded", "o": "succeeded"}
    assert detail.json()["output"]["items"][0]["json"]["result"]["status"] == 200


def test_running_app_webhook_ai_structured_approval_final_action(live_api):
    token, workspace_id = _auth(live_api)
    headers = {"Authorization": f"Bearer {token}"}
    definition = {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "E2E webhook path",
        "nodes": [
            {"id": "t", "type": "trigger.webhook", "name": "Webhook Trigger", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "ai", "type": "ai.extract", "name": "AI Processing", "position": {"x": 220, "y": 0}, "parameters": {"instruction": "Extract invoice fields", "model": "local", "schema": {"type": "object"}}},
            {"id": "out", "type": "ai.extract", "name": "Structured Output", "position": {"x": 440, "y": 0}, "parameters": {"instruction": "Normalize", "model": "local", "schema": {"type": "object"}}},
            {"id": "ap", "type": "util.approval", "name": "Approval", "position": {"x": 660, "y": 0}, "parameters": {"message": "Approve final action"}},
            {"id": "final", "type": "util.output", "name": "Final Action", "position": {"x": 880, "y": 0}, "parameters": {"label": "approved-action"}},
        ],
        "connections": [
            {"id": "1", "source": "t", "target": "ai"},
            {"id": "2", "source": "ai", "target": "out"},
            {"id": "3", "source": "out", "target": "ap"},
            {"id": "4", "source": "ap", "target": "final"},
        ],
        "settings": {},
    }
    created = httpx.post(f"{live_api}/api/workspaces/{workspace_id}/workflows", headers=headers, json={"name": "E2E webhook path", "definition": definition}, timeout=10)
    assert created.status_code == 200, created.text
    workflow_id = created.json()["id"]
    published = httpx.post(f"{live_api}/api/workspaces/{workspace_id}/workflows/{workflow_id}/publish", headers=headers, timeout=10)
    assert published.status_code == 200, published.text
    hook = httpx.get(f"{live_api}/api/workspaces/{workspace_id}/workflows/{workflow_id}/webhook", headers=headers, timeout=10)
    path = hook.json()["url"].rsplit("/", 1)[-1]
    import hashlib
    import hmac
    import json

    secret = published.json()["webhookSecret"]
    body = json.dumps({"invoice": "INV-9", "vendor": "Northwind"}).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    triggered = httpx.post(
        f"{live_api}/hooks/{path}",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": signature},
        timeout=20,
    )
    assert triggered.status_code == 200, triggered.text
    execution_id = triggered.json()["executionId"]
    waiting = httpx.get(f"{live_api}/api/workspaces/{workspace_id}/executions/{execution_id}", headers=headers, timeout=10)
    assert waiting.json()["status"] == "waiting"
    approvals = httpx.get(f"{live_api}/api/workspaces/{workspace_id}/approvals", headers=headers, timeout=10)
    pending = [item for item in approvals.json() if item["status"] == "pending"]
    assert pending
    decided = httpx.post(f"{live_api}/api/workspaces/{workspace_id}/approvals/{pending[0]['id']}/approved", headers=headers, timeout=20)
    assert decided.status_code == 200, decided.text
    detail = httpx.get(f"{live_api}/api/workspaces/{workspace_id}/executions/{execution_id}", headers=headers, timeout=10)
    assert detail.json()["status"] == "succeeded", detail.json()
    assert detail.json()["output"]["items"][0]["json"]["label"] == "approved-action"
