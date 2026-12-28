import hashlib
import hmac
import json
from uuid import UUID

from app.config import get_settings
from app.db import SessionLocal
from app.models import AuditEvent, User, WebhookRegistration, WorkspaceMembership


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


def _post(client, path, secret, body=b'{"ok": true}'):
    return client.post(f"/hooks/{path}", content=body, headers={"Content-Type": "application/json", "X-Nexus-Signature": _sign(secret, body)})


def _workflow_url(auth_client):
    workflow = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows").json()[0]
    return f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow['id']}"


def _forget_encrypted_secret():
    """Leave the registration as it was before signatures were required."""
    db = SessionLocal()
    try:
        db.query(WebhookRegistration).update({"encrypted_secret": None})
        db.commit()
    finally:
        db.close()


def test_non_ascii_webhook_signature_is_rejected(auth_client):
    path, _secret = _published_webhook(auth_client)
    for signature in ("sha256=\u00ff\u00e9".encode("latin-1"), "\u20ac".encode()):
        response = auth_client.post(f"/hooks/{path}", content=b"{}", headers={"X-Nexus-Signature": signature})
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid webhook signature"


def test_rotating_the_secret_replaces_it_and_shows_it_once(auth_client, caplog):
    path, old = _published_webhook(auth_client)
    url = _workflow_url(auth_client)
    rotated = auth_client.post(f"{url}/webhook/rotate-secret")
    assert rotated.status_code == 200, rotated.text
    assert rotated.headers["cache-control"] == "no-store"
    new = rotated.json()["webhookSecret"]
    assert new != old
    assert _post(auth_client, path, old).status_code == 401
    assert _post(auth_client, path, new).status_code == 200
    for later in (auth_client.get(f"{url}/triggers"), auth_client.get(f"{url}/webhook"), auth_client.get(url), auth_client.post(f"{url}/publish")):
        assert new not in later.text and "webhookSecret" not in later.text
    assert new not in caplog.text
    db = SessionLocal()
    try:
        hook = db.query(WebhookRegistration).one()
        assert new.encode() not in hook.encrypted_secret and new not in hook.secret_hash
        event = db.query(AuditEvent).filter(AuditEvent.action == "webhook.rotate_secret").one()
        assert new not in str(event.data)
    finally:
        db.close()


def test_secret_rotation_requires_an_editor_of_the_workspace(auth_client):
    _published_webhook(auth_client)
    url = _workflow_url(auth_client)
    outsider = auth_client.post(
        "/api/auth/register", json={"email": "other@example.com", "password": "correct-horse", "display_name": "Other"}
    ).json()
    headers = {"Authorization": f"Bearer {outsider['token']}"}
    assert auth_client.post(f"{url}/webhook/rotate-secret", headers=headers).status_code == 404
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == "other@example.com").one()
        db.add(WorkspaceMembership(workspace_id=UUID(auth_client.workspace_id), user_id=user.id, role="viewer"))
        db.commit()
    finally:
        db.close()
    assert auth_client.post(f"{url}/webhook/rotate-secret", headers=headers).status_code == 403
    missing = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "No hook"}).json()
    assert auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{missing['id']}/webhook/rotate-secret").status_code == 404


def test_registration_without_a_stored_secret_fails_closed_until_rotated(auth_client):
    path, old = _published_webhook(auth_client)
    url = _workflow_url(auth_client)
    _forget_encrypted_secret()
    for response in (auth_client.post(f"/hooks/{path}", content=b"{}"), _post(auth_client, path, old)):
        assert response.status_code == 401
        assert "Rotate its secret" in response.json()["detail"]
    assert auth_client.get(f"{url}/triggers").json()["webhook"]["hasSecret"] is False
    new = auth_client.post(f"{url}/webhook/rotate-secret").json()["webhookSecret"]
    assert _post(auth_client, path, new).status_code == 200
    assert auth_client.post(f"/hooks/{path}", content=b"{}").status_code == 401


def test_republishing_issues_a_secret_when_none_is_stored(auth_client):
    path, _old = _published_webhook(auth_client)
    _forget_encrypted_secret()
    published = auth_client.post(f"{_workflow_url(auth_client)}/publish").json()
    assert _post(auth_client, path, published["webhookSecret"]).status_code == 200


def test_webhook_follows_the_published_definition(auth_client):
    path, secret = _published_webhook(auth_client)
    url = _workflow_url(auth_client)
    with_hook = auth_client.get(url).json()["definition"]
    without = json.loads(json.dumps(with_hook))
    without["nodes"][0]["type"] = "trigger.manual"
    for definition, expected in ((without, 404), (with_hook, 200)):
        assert auth_client.put(url, json={"definition": definition}).status_code == 200
        assert auth_client.post(f"{url}/publish").status_code == 200
        assert _post(auth_client, path, secret).status_code == expected
    assert auth_client.delete(url).status_code == 200
    assert _post(auth_client, path, secret).status_code == 404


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
