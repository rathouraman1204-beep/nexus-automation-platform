def approval_flow():
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Webhook AI approval",
        "nodes": [
            {"id": "t", "type": "trigger.webhook", "name": "Webhook Trigger", "position": {"x": 0, "y": 0}, "parameters": {}},
            {
                "id": "ai",
                "type": "ai.extract",
                "name": "AI Processing",
                "position": {"x": 220, "y": 0},
                "parameters": {
                    "instruction": "Extract invoice fields",
                    "model": "local",
                    "schema": {"type": "object", "properties": {"vendor": {"type": "string"}, "amount": {"type": "number"}}},
                },
            },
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


def test_webhook_ai_structured_approval_final_action(auth_client):
    workspace_id = auth_client.workspace_id
    created = auth_client.post(
        f"/api/workspaces/{workspace_id}/workflows",
        json={"name": "Webhook AI approval", "definition": approval_flow()},
    )
    assert created.status_code == 200, created.text
    workflow_id = created.json()["id"]
    published = auth_client.post(f"/api/workspaces/{workspace_id}/workflows/{workflow_id}/publish")
    assert published.status_code == 200, published.text
    hook = auth_client.get(f"/api/workspaces/{workspace_id}/workflows/{workflow_id}/webhook")
    assert hook.json()["registered"] is True
    path = hook.json()["url"].rsplit("/", 1)[-1]
    import hashlib
    import hmac
    import json

    secret = published.json()["webhookSecret"]
    body = json.dumps({"invoice": "INV-9", "vendor": "Northwind"}).encode()
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    triggered = auth_client.post(f"/hooks/{path}", content=body, headers={"Content-Type": "application/json", "X-Nexus-Signature": signature})
    assert triggered.status_code == 200, triggered.text
    execution_id = triggered.json()["executionId"]
    detail = auth_client.get(f"/api/workspaces/{workspace_id}/executions/{execution_id}")
    assert detail.json()["status"] == "waiting"
    approvals = auth_client.get(f"/api/workspaces/{workspace_id}/approvals")
    pending = [item for item in approvals.json() if item["status"] == "pending"]
    assert pending
    decided = auth_client.post(f"/api/workspaces/{workspace_id}/approvals/{pending[0]['id']}/approved")
    assert decided.status_code == 200, decided.text
    detail = auth_client.get(f"/api/workspaces/{workspace_id}/executions/{execution_id}")
    assert detail.json()["status"] == "succeeded", detail.json()
    assert detail.json()["output"]["items"][0]["json"]["label"] == "approved-action"


def test_generated_workflow_stays_draft(auth_client):
    response = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows/generate",
        json={
            "prompt": "Whenever I receive an invoice in Gmail, extract the vendor, invoice number, amount and due date, save the information in Google Sheets and notify me through Telegram.",
            "provider": "local",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["activated"] is False
    assert body["workflow"]["status"] == "draft"
    assert body["plan"]["activateAutomatically"] is False
    types = {node["type"] for node in body["definition"]["nodes"]}
    assert "ai.extract" in types
    assert "util.approval" in types
