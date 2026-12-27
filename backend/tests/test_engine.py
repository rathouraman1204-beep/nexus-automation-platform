from app.engine.runtime import execute_workflow
from app.engine.validator import WorkflowValidationError, validate_workflow
from app.models import WorkflowExecution
from app.db import SessionLocal


def demo_definition():
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Demo path",
        "nodes": [
            {"id": "t", "type": "trigger.manual", "name": "Manual Trigger", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "s", "type": "transform.set", "name": "Transform Data", "position": {"x": 200, "y": 0}, "parameters": {"values": {"amount": 12, "vendor": "Acme"}, "keepInput": True}},
            {"id": "c", "type": "logic.if", "name": "Condition", "position": {"x": 400, "y": 0}, "parameters": {"field": "amount", "operator": "gt", "value": 10}},
            {
                "id": "h",
                "type": "http.request",
                "name": "HTTP Request",
                "position": {"x": 600, "y": 0},
                "parameters": {"method": "GET", "url": "http://127.0.0.1:8099/generic/health", "failOnHttpError": True},
            },
            {"id": "o", "type": "util.output", "name": "Execution Result", "position": {"x": 800, "y": 0}, "parameters": {"label": "done"}},
        ],
        "connections": [
            {"id": "c1", "source": "t", "target": "s", "sourceHandle": "main", "targetHandle": "main"},
            {"id": "c2", "source": "s", "target": "c", "sourceHandle": "main", "targetHandle": "main"},
            {"id": "c3", "source": "c", "target": "h", "sourceHandle": "true", "targetHandle": "main"},
            {"id": "c4", "source": "h", "target": "o", "sourceHandle": "main", "targetHandle": "main"},
        ],
        "settings": {"timezone": "UTC", "timeoutSeconds": 60, "maxLoopIterations": 10},
    }


def test_validate_rejects_unknown_node():
    definition = demo_definition()
    definition["nodes"][1]["type"] = "not.a.node"
    try:
        validate_workflow(definition)
        assert False, "expected validation error"
    except WorkflowValidationError as exc:
        assert any("Unknown node type" in item for item in exc.errors)


def test_manual_transform_condition_http_result(auth_client):
    workspace_id = auth_client.workspace_id
    created = auth_client.post(
        f"/api/workspaces/{workspace_id}/workflows",
        json={"name": "Demo path", "definition": demo_definition()},
    )
    assert created.status_code == 200, created.text
    workflow_id = created.json()["id"]
    run = auth_client.post(f"/api/workspaces/{workspace_id}/workflows/{workflow_id}/run", json={"test": True, "input": {"source": "test"}})
    assert run.status_code == 200, run.text
    assert run.json()["status"] == "succeeded", run.json()
    execution_id = run.json()["id"]
    detail = auth_client.get(f"/api/workspaces/{workspace_id}/executions/{execution_id}")
    assert detail.status_code == 200
    statuses = {node["nodeKey"]: node["status"] for node in detail.json()["nodes"]}
    assert statuses["t"] == "succeeded"
    assert statuses["s"] == "succeeded"
    assert statuses["c"] == "succeeded"
    assert statuses["h"] == "succeeded"
    assert statuses["o"] == "succeeded"
    output = detail.json()["output"]["items"][0]["json"]
    assert output["label"] == "done"
    assert output["result"]["status"] == 200


def test_loop_limit(auth_client):
    definition = {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Loop",
        "nodes": [
            {"id": "t", "type": "trigger.manual", "name": "Manual", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "i", "type": "transform.iterate", "name": "Iterate", "position": {"x": 200, "y": 0}, "parameters": {"field": "rows"}},
            {"id": "l", "type": "logic.loop", "name": "Loop", "position": {"x": 400, "y": 0}, "parameters": {"maxIterations": 2}},
            {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 600, "y": 0}, "parameters": {}},
        ],
        "connections": [
            {"id": "1", "source": "t", "target": "i"},
            {"id": "2", "source": "i", "target": "l"},
            {"id": "3", "source": "l", "target": "o", "sourceHandle": "done"},
        ],
        "settings": {"maxLoopIterations": 2},
    }
    created = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Loop", "definition": definition})
    assert created.status_code == 200, created.text
    run = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows/{created.json()['id']}/run",
        json={"test": True, "input": {"rows": [{"n": 1}, {"n": 2}, {"n": 3}]}},
    )
    assert run.json()["status"] == "failed"
    assert "max iterations" in (run.json()["error"] or "")


def test_cancel_flag(auth_client):
    created = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Cancel me", "definition": demo_definition()})
    workflow_id = created.json()["id"]
    # Create a queued execution and cancel before inline run by calling cancel on a waiting approval workflow.
    definition = demo_definition()
    definition["nodes"].insert(
        3,
        {"id": "a", "type": "util.approval", "name": "Approval", "position": {"x": 500, "y": 80}, "parameters": {"message": "ok"}},
    )
    definition["connections"] = [
        {"id": "c1", "source": "t", "target": "s"},
        {"id": "c2", "source": "s", "target": "c"},
        {"id": "c3", "source": "c", "target": "a", "sourceHandle": "true"},
        {"id": "c4", "source": "a", "target": "h"},
        {"id": "c5", "source": "h", "target": "o"},
    ]
    created = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Wait", "definition": definition})
    run = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{created.json()['id']}/run", json={"test": True, "input": {}})
    assert run.json()["status"] == "waiting"
    cancelled = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/executions/{run.json()['id']}/cancel")
    assert cancelled.json()["status"] == "cancelled"
