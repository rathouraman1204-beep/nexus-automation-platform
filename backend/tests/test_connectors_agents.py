def test_mock_connectors_round_trip(auth_client):
    samples = [
        ("gmail", "oauth2", {"access_token": "mock", "mock": True, "mock_provider": "gmail"}),
        ("google_drive", "oauth2", {"access_token": "mock", "mock": True, "mock_provider": "google_drive"}),
        ("google_sheets", "oauth2", {"access_token": "mock", "mock": True, "mock_provider": "google_sheets", "spreadsheet_id": "sheet-1"}),
        ("telegram", "bot_token", {"bot_token": "mock", "mock": True, "mock_provider": "telegram"}),
        ("github", "api_key", {"token": "mock", "mock": True, "mock_provider": "github"}),
        ("slack", "bot_token", {"token": "mock", "mock": True, "mock_provider": "slack"}),
        ("discord", "bot_token", {"bot_token": "mock", "mock": True, "mock_provider": "discord"}),
        ("notion", "api_key", {"token": "mock", "mock": True, "mock_provider": "notion"}),
        ("rest", "api_key", {"base_url": "http://127.0.0.1:8099/generic", "test_url": "http://127.0.0.1:8099/generic/health", "token": "mock"}),
        ("webhook", "hmac", {"secret": "abc"}),
    ]
    for key, auth_type, payload in samples:
        created = auth_client.post(
            f"/api/workspaces/{auth_client.workspace_id}/credentials",
            json={"name": key, "integration_key": key, "auth_type": auth_type, "payload": payload},
        )
        assert created.status_code == 200, created.text
        tested = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/credentials/{created.json()['id']}/test")
        assert tested.json()["ok"] is True, (key, tested.text)
        assert tested.json()["status"] == "connected"


def test_agent_runtime_and_memory(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/agents",
        json={
            "name": "Analyst",
            "instructions": "Be brief.",
            "provider": "local",
            "model": "local",
            "tools": ["memory_write", "memory_read"],
            "max_iterations": 3,
        },
    )
    assert created.status_code == 200, created.text
    agent_id = created.json()["id"]
    chat = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/agents/{agent_id}/chat",
        json={"message": "Summarize the invoice process"},
    )
    assert chat.status_code == 200, chat.text
    assert chat.json()["status"] == "succeeded"
    assert "Local provider response" in chat.json()["output"]["text"]
    paused = auth_client.patch(f"/api/workspaces/{auth_client.workspace_id}/agents/{agent_id}", json={"status": "paused"})
    assert paused.json()["status"] == "paused"
    blocked = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/agents/{agent_id}/chat", json={"message": "Hello"})
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "Agent is paused. Activate it to chat."


def test_agent_answers_after_a_tool_result(auth_client, monkeypatch):
    from app.agents.providers import LocalTestProvider

    base = f"/api/workspaces/{auth_client.workspace_id}/agents"
    agent = auth_client.post(base, json={"name": "Tools", "tools": ["memory_read"], "max_iterations": 3}).json()
    seen = []
    complete = LocalTestProvider.complete

    def recording(self, **kwargs):
        seen.append([dict(message) for message in kwargs["messages"]])
        return complete(self, **kwargs)

    monkeypatch.setattr(LocalTestProvider, "complete", recording)
    chat = auth_client.post(f"{base}/{agent['id']}/chat", json={"message": "Use a tool"}).json()
    assert chat["status"] == "succeeded", chat
    # Chat completion APIs reject tool results that do not name their call.
    assert seen[-1][-1]["tool_call_id"] == seen[-1][-2]["tool_calls"][0]["id"]


def test_team_runtime(auth_client):
    members = {}
    for role in ["supervisor", "research", "analysis", "execution", "verification"]:
        created = auth_client.post(
            f"/api/workspaces/{auth_client.workspace_id}/agents",
            json={"name": role, "instructions": f"You are the {role} agent. Do not use the word fail.", "provider": "local", "model": "local"},
        )
        members[role] = created.json()["id"]
    team = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/teams",
        json={"name": "Ops team", "members": members, "max_hops": 8, "max_delegation_depth": 4},
    )
    assert team.status_code == 200, team.text
    run = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/teams/{team.json()['id']}/run",
        json={"message": "Prepare a short operations brief"},
    )
    assert run.status_code == 200, run.text
    assert run.json()["status"] == "succeeded", run.json()
    assert run.json()["output"]["hops"] <= 8


def test_team_with_default_limits_completes(auth_client):
    base = f"/api/workspaces/{auth_client.workspace_id}"
    members = {
        role: auth_client.post(f"{base}/agents", json={"name": role}).json()["id"]
        for role in ["supervisor", "research", "analysis", "execution", "verification"]
    }
    team = auth_client.post(f"{base}/teams", json={"name": "Defaults", "members": members}).json()
    run = auth_client.post(f"{base}/teams/{team['id']}/run", json={"message": "Prepare a brief"}).json()
    assert run["status"] == "succeeded", run


def test_code_sandbox_runs_out_of_process(auth_client):
    definition = {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Code",
        "nodes": [
            {"id": "t", "type": "trigger.manual", "name": "Manual", "position": {"x": 0, "y": 0}, "parameters": {}},
            {
                "id": "c",
                "type": "code.python",
                "name": "Code",
                "position": {"x": 200, "y": 0},
                "parameters": {"code": "output_items = [{'json': {'n': items[0]['json'].get('n', 0) + 1}}]", "timeoutSeconds": 8},
            },
        ],
        "connections": [{"id": "1", "source": "t", "target": "c"}],
        "settings": {},
    }
    created = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Code", "definition": definition})
    run = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows/{created.json()['id']}/run",
        json={"test": True, "input": {"n": 4}},
    )
    assert run.json()["status"] == "succeeded", run.json()
    detail = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/executions/{run.json()['id']}")
    assert detail.json()["output"]["items"][0]["json"]["n"] == 5


def test_import_export_round_trip(auth_client):
    created = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Export me"})
    exported = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{created.json()['id']}/export")
    assert exported.json()["schema"] == "nexus.workflow"
    imported = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows/import",
        json={"definition": exported.json()},
    )
    assert imported.status_code == 200
    assert imported.json()["status"] == "draft"
