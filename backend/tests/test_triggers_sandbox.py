from app.engine.sandbox import SandboxError, isolation_capabilities, run_python


def poll_workflow():
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Poll flow",
        "nodes": [
            {
                "id": "t",
                "type": "trigger.poll",
                "name": "Polling Trigger",
                "position": {"x": 0, "y": 0},
                "parameters": {
                    "url": "http://127.0.0.1:8099/generic/poll",
                    "intervalSeconds": 5,
                    "itemsPath": "items",
                    "idField": "id",
                },
            },
            {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 240, "y": 0}, "parameters": {"label": "polled"}},
        ],
        "connections": [{"id": "1", "source": "t", "target": "o"}],
        "settings": {},
    }


def event_workflow():
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Event flow",
        "nodes": [
            {"id": "t", "type": "trigger.event", "name": "Event Trigger", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 240, "y": 0}, "parameters": {"label": "event"}},
        ],
        "connections": [{"id": "1", "source": "t", "target": "o"}],
        "settings": {},
    }


def test_polling_trigger_uses_durable_cursor(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows",
        json={"name": "Poll flow", "definition": poll_workflow()},
    )
    assert created.status_code == 200, created.text
    workflow_id = created.json()["id"]
    published = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/publish")
    assert published.status_code == 200, published.text
    first = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    assert first.status_code == 200, first.text
    assert first.json()["results"][0]["newItems"] >= 1
    second = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    assert second.status_code == 200, second.text
    # The mock poller adds one new item each call, so the second poll should see only the unseen item.
    assert second.json()["results"][0]["newItems"] == 1
    info = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/triggers")
    assert info.json()["polls"][0]["cursorSize"] >= 2
    executions = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/executions")
    poll_runs = [item for item in executions.json() if item["triggerType"] == "poll"]
    assert poll_runs
    assert poll_runs[0]["status"] == "succeeded"


def test_event_trigger_persists_and_runs(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows",
        json={"name": "Event flow", "definition": event_workflow()},
    )
    workflow_id = created.json()["id"]
    published = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/publish")
    assert published.status_code == 200, published.text
    info = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/triggers")
    assert info.json()["event"]["active"] is True
    token = info.json()["event"]["url"].rsplit("/", 1)[-1]
    received = auth_client.post(f"/events/{token}", json={"kind": "invoice.received", "id": "evt-1"})
    assert received.status_code == 200, received.text
    assert received.json()["eventId"]
    execution_id = received.json()["executionId"]
    detail = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/executions/{execution_id}")
    assert detail.json()["status"] == "succeeded"
    assert detail.json()["triggerType"] == "event"


def test_sandbox_blocks_network_and_file_escape():
    caps = isolation_capabilities()
    assert caps["subprocessFallback"] is False
    assert caps["containerRuntime"] in {"podman", "docker"}
    try:
        run_python("import socket\noutput_items = items", [{"json": {}}], timeout=3)
        raise AssertionError("socket import should be blocked")
    except SandboxError:
        pass
    try:
        run_python("open('/etc/passwd')\noutput_items = items", [{"json": {}}], timeout=3)
        raise AssertionError("file escape should be blocked")
    except SandboxError:
        pass
    result = run_python("output_items = [{'json': {'ok': True}}]", [{"json": {}}], timeout=8)
    assert result[0]["json"]["ok"] is True
    caps = isolation_capabilities()
    assert caps["subprocessFallback"] is False
    assert caps["containerRuntime"] in {"podman", "docker"}
    assert caps["rootless"] is True
    assert caps["networkDisabled"] is True
    assert "not enforced" in caps["apparmor"] or caps["apparmor"].startswith("profile reported:")

