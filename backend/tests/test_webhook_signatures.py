import hashlib
import hmac
import json

from app.config import get_settings


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _published_webhook(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows",
        json={
            "name": "Signed hook",
            "definition": {
                "schema": "nexus.workflow",
                "schemaVersion": 1,
                "name": "Signed hook",
                "nodes": [
                    {"id": "t", "type": "trigger.webhook", "name": "Webhook", "position": {"x": 0, "y": 0}, "parameters": {}},
                    {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 200, "y": 0}, "parameters": {}},
                ],
                "connections": [{"id": "1", "source": "t", "target": "o"}],
                "settings": {},
            },
        },
    )
    workflow_id = created.json()["id"]
    published = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/publish")
    secret = published.json()["webhookSecret"]
    hook = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/webhook")
    path = hook.json()["url"].rsplit("/", 1)[-1]
    return path, secret


def test_valid_webhook_signature_is_accepted(auth_client):
    path, secret = _published_webhook(auth_client)
    body = json.dumps({"ok": True}).encode()
    response = auth_client.post(f"/hooks/{path}", content=body, headers={"Content-Type": "application/json", "X-Nexus-Signature": _sign(secret, body)})
    assert response.status_code == 200, response.text
    assert response.json()["executionId"]


def test_missing_webhook_signature_is_rejected(auth_client):
    path, _secret = _published_webhook(auth_client)
    response = auth_client.post(f"/hooks/{path}", json={"ok": True})
    assert response.status_code == 401


def test_invalid_webhook_signature_is_rejected(auth_client):
    path, _secret = _published_webhook(auth_client)
    body = json.dumps({"ok": True}).encode()
    response = auth_client.post(
        f"/hooks/{path}",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": "sha256=deadbeef"},
    )
    assert response.status_code == 401


def test_tampered_webhook_body_is_rejected(auth_client):
    path, secret = _published_webhook(auth_client)
    original = json.dumps({"ok": True}).encode()
    tampered = json.dumps({"ok": False}).encode()
    response = auth_client.post(
        f"/hooks/{path}",
        content=tampered,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": _sign(secret, original)},
    )
    assert response.status_code == 401


def test_unverified_signature_header_is_never_accepted(auth_client, monkeypatch):
    path, secret = _published_webhook(auth_client)
    monkeypatch.setenv("NEXUS_ENV", "production")
    get_settings.cache_clear()
    body = json.dumps({"ok": True}).encode()
    missing = auth_client.post(f"/hooks/{path}", content=body, headers={"Content-Type": "application/json"})
    bad = auth_client.post(
        f"/hooks/{path}",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": "sha256=00"},
    )
    good = auth_client.post(
        f"/hooks/{path}",
        content=body,
        headers={"Content-Type": "application/json", "X-Nexus-Signature": _sign(secret, body)},
    )
    get_settings.cache_clear()
    assert missing.status_code == 401
    assert bad.status_code == 401
    assert good.status_code == 200, good.text
