from app.security import SSRFError, assert_safe_url, decrypt_payload, encrypt_payload, redact


def test_credentials_are_encrypted_and_never_returned(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/credentials",
        json={
            "name": "Telegram bot",
            "integration_key": "telegram",
            "auth_type": "bot_token",
            "payload": {"bot_token": "super-secret-token", "mock": True, "mock_provider": "telegram"},
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert "super-secret-token" not in str(body)
    assert body["status"] == "untested"
    listed = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/credentials")
    assert "super-secret-token" not in listed.text
    tested = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/credentials/{body['id']}/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True
    assert tested.json()["status"] == "connected"
    assert "super-secret-token" not in tested.text


def test_failed_connection_is_not_marked_connected(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/credentials",
        json={
            "name": "Bad telegram",
            "integration_key": "telegram",
            "auth_type": "bot_token",
            "payload": {"bot_token": ""},
        },
    )
    tested = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/credentials/{created.json()['id']}/test")
    assert tested.json()["ok"] is False
    assert tested.json()["status"] == "error"


def test_ssrf_blocks_localhost_and_metadata():
    for url in ["http://127.0.0.1/admin", "http://localhost/latest", "http://169.254.169.254/latest/meta-data"]:
        try:
            assert_safe_url(url, allow_mock=False)
            raise AssertionError(f"should block {url}")
        except SSRFError:
            pass


def test_http_node_blocks_ssrf(auth_client):
    definition = {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "SSRF",
        "nodes": [
            {"id": "t", "type": "trigger.manual", "name": "Manual", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "h", "type": "http.request", "name": "HTTP", "position": {"x": 200, "y": 0}, "parameters": {"url": "http://127.0.0.1:9/secret", "method": "GET"}},
        ],
        "connections": [{"id": "1", "source": "t", "target": "h"}],
        "settings": {},
    }
    created = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "SSRF", "definition": definition})
    run = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{created.json()['id']}/run", json={"test": True})
    assert run.json()["status"] == "failed"
    assert "not allowed" in (run.json()["error"] or "").lower() or "allowed" in (run.json()["error"] or "").lower()


def test_redact_and_roundtrip_encryption():
    token = encrypt_payload({"api_key": "abc", "name": "n"})
    assert b"abc" not in token
    assert decrypt_payload(token)["api_key"] == "abc"
    assert redact({"authorization": "Bearer secret", "ok": True})["authorization"] == "[redacted]"


def test_workspace_isolation(client):
    first = client.post("/api/auth/register", json={"email": "one@example.com", "password": "correct-horse", "display_name": "One"}).json()
    second = client.post("/api/auth/register", json={"email": "two@example.com", "password": "correct-horse", "display_name": "Two"}).json()
    created = client.post(
        f"/api/workspaces/{first['workspaceId']}/workflows",
        headers={"Authorization": f"Bearer {first['token']}"},
        json={"name": "Private"},
    )
    assert created.status_code == 200
    leaked = client.get(
        f"/api/workspaces/{first['workspaceId']}/workflows/{created.json()['id']}",
        headers={"Authorization": f"Bearer {second['token']}"},
    )
    assert leaked.status_code == 404
