from uuid import UUID, uuid4

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app import db as db_module
from app.agents.runtime import TEAM_ROLES, AgentRuntimeError, run_agent
from app.main import app
from app.models import Agent, ApprovalRequest, Workflow, WorkflowExecution, WorkflowVersion
from app.rls import ALL_TABLES, RLS_ROLE, WORKSPACE_TABLES, bind_user, bind_workspace


def _account(client, name):
    response = client.post(
        "/api/auth/register",
        json={"email": f"{name}@example.com", "password": "correct-horse", "display_name": name},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return {"headers": {"Authorization": f"Bearer {body['token']}"}, "ws": body["workspaceId"], "id": body["user"]["id"]}


def _definition(node):
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Probe",
        "nodes": [
            {"id": "t", "type": "trigger.manual", "name": "Manual", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "n", "name": "Node", "position": {"x": 200, "y": 0}, "parameters": {}, **node},
        ],
        "connections": [{"id": "1", "source": "t", "target": "n"}],
        "settings": {},
    }


@pytest.fixture()
def tenants(client):
    alice = _account(client, "alice")
    bob = _account(client, "bob")
    base = f"/api/workspaces/{alice['ws']}"
    h = alice["headers"]

    workflow = client.post(f"{base}/workflows", headers=h, json={"name": "alice-secret-flow"}).json()
    execution = client.post(f"{base}/workflows/{workflow['id']}/run", headers=h, json={"test": True}).json()
    credential = client.post(
        f"{base}/credentials",
        headers=h,
        json={"name": "alice-secret-cred", "integration_key": "telegram", "auth_type": "bot_token",
              "payload": {"bot_token": "alice-token", "mock": True, "mock_provider": "telegram"}},
    ).json()
    assert client.post(f"{base}/credentials/{credential['id']}/test", headers=h).json()["ok"] is True
    agent = client.post(f"{base}/agents", headers=h, json={"name": "alice-secret-agent"}).json()
    chat = client.post(f"{base}/agents/{agent['id']}/chat", headers=h, json={"message": "alice-private-chat"}).json()
    team = client.post(
        f"{base}/teams", headers=h, json={"name": "alice-secret-team", "members": {role: agent["id"] for role in TEAM_ROLES}}
    ).json()
    db = db_module.SessionLocal()
    try:
        approval = ApprovalRequest(workspace_id=UUID(alice["ws"]), action="alice-secret-approval", payload={}, status="pending")
        db.add(approval)
        db.commit()
        approval_id = str(approval.id)
    finally:
        db.close()
    alice.update(
        workflow=workflow["id"], version=workflow["draftVersionId"], execution=execution["id"],
        credential=credential["id"], agent=agent["id"], conversation=chat["conversationId"],
        team=team["id"], approval=approval_id,
    )
    return alice, bob


def _resource_routes(a):
    return [
        ("GET", f"workflows/{a['workflow']}", None),
        ("PUT", f"workflows/{a['workflow']}", {"definition": _definition({"type": "util.log"})}),
        ("POST", f"workflows/{a['workflow']}/publish", None),
        ("GET", f"workflows/{a['workflow']}/triggers", None),
        ("POST", f"workflows/{a['workflow']}/poll", None),
        ("POST", f"workflows/{a['workflow']}/run", {"test": True}),
        ("GET", f"workflows/{a['workflow']}/export", None),
        ("GET", f"workflows/{a['workflow']}/webhook", None),
        ("DELETE", f"workflows/{a['workflow']}", None),
        ("GET", f"executions/{a['execution']}", None),
        ("POST", f"executions/{a['execution']}/cancel", None),
        ("POST", f"executions/{a['execution']}/retry", None),
        ("POST", f"approvals/{a['approval']}/approved", None),
        ("GET", f"credentials/{a['credential']}", None),
        ("POST", f"credentials/{a['credential']}/test", None),
        ("DELETE", f"credentials/{a['credential']}", None),
        ("GET", f"agents/{a['agent']}", None),
        ("PATCH", f"agents/{a['agent']}", {"name": "hijacked"}),
        ("POST", f"agents/{a['agent']}/chat", {"message": "hello"}),
        ("GET", f"agents/{a['agent']}/conversations/{a['conversation']}", None),
        ("POST", f"teams/{a['team']}/run", {"message": "hello"}),
    ]


def test_every_workspace_route_requires_auth_and_membership(client, tenants):
    alice, bob = tenants
    checked = 0
    for route in app.routes:
        if not isinstance(route, APIRoute) or "{workspace_id}" not in route.path:
            continue
        path = route.path.replace("{workspace_id}", alice["ws"])
        for param in route.param_convertors:
            path = path.replace("{" + param + "}", str(uuid4()))
        body = {
            "name": "probe", "definition": _definition({"type": "util.log"}), "prompt": "make a workflow",
            "message": "hello", "members": {}, "email": "x@example.com", "role": "viewer",
            "integration_key": "telegram", "auth_type": "bot_token", "payload": {},
        }
        for method in route.methods:
            anonymous = client.request(method, path, json=body)
            assert anonymous.status_code == 401, (method, route.path, anonymous.text)
            foreign = client.request(method, path, headers=bob["headers"], json=body)
            assert foreign.status_code == 404, (method, route.path, foreign.text)
            assert "alice-secret" not in foreign.text
            checked += 1
    assert checked > 30


def test_foreign_resource_ids_are_not_found_in_either_workspace(client, tenants):
    alice, bob = tenants
    for method, suffix, body in _resource_routes(alice):
        for workspace in (alice["ws"], bob["ws"]):
            response = client.request(method, f"/api/workspaces/{workspace}/{suffix}", headers=bob["headers"], json=body)
            assert response.status_code == 404, (method, suffix, response.text)
            assert "alice-secret" not in response.text and "alice-private" not in response.text

    own = client.get(f"/api/workspaces/{alice['ws']}/workflows/{alice['workflow']}", headers=alice["headers"]).json()
    assert own["status"] == "draft" and own["draftVersionId"] == alice["version"]
    agent = client.get(f"/api/workspaces/{alice['ws']}/agents/{alice['agent']}", headers=alice["headers"]).json()
    assert agent["name"] == "alice-secret-agent"
    assert client.get(f"/api/workspaces/{alice['ws']}/credentials/{alice['credential']}", headers=alice["headers"]).status_code == 200


def test_workspace_collections_only_contain_own_data(client, tenants):
    alice, bob = tenants
    for collection in ("workflows", "executions", "credentials", "agents", "teams", "approvals", "members", "integrations", "overview"):
        response = client.get(f"/api/workspaces/{bob['ws']}/{collection}", headers=bob["headers"])
        assert response.status_code == 200, response.text
        assert "alice" not in response.text
    filtered = client.get(f"/api/workspaces/{bob['ws']}/executions", params={"workflow_id": alice["workflow"]}, headers=bob["headers"])
    assert filtered.json() == []
    assert [w["id"] for w in client.get("/api/workspaces", headers=bob["headers"]).json()] == [bob["ws"]]
    detail = client.get(f"/api/workspaces/{alice['ws']}/executions/{alice['execution']}", headers=alice["headers"]).json()
    assert detail["logs"] and detail["nodes"]


def test_body_supplied_foreign_ids_are_rejected(client, tenants):
    alice, bob = tenants
    base = f"/api/workspaces/{bob['ws']}"
    h = bob["headers"]
    agent = client.post(f"{base}/agents", headers=h, json={"name": "bob-agent"}).json()

    chat = client.post(f"{base}/agents/{agent['id']}/chat", headers=h, json={"message": "hi", "conversation_id": alice["conversation"]})
    assert chat.status_code == 404
    messages = client.get(f"{base}/agents/{agent['id']}/conversations/{alice['conversation']}", headers=h)
    assert messages.status_code == 404

    team = client.post(f"{base}/teams", headers=h, json={"name": "t", "members": {role: alice["agent"] for role in TEAM_ROLES}})
    assert team.status_code == 404

    for node, expected in (
        ({"type": "http.request", "parameters": {"url": "http://127.0.0.1:8099/generic/health"}, "credentialId": alice["credential"]}, "Credential not found"),
        ({"type": "ai.agent", "parameters": {"agentId": alice["agent"]}}, "Agent not found"),
    ):
        workflow = client.post(f"{base}/workflows", headers=h, json={"name": "probe", "definition": _definition(node)}).json()
        run = client.post(f"{base}/workflows/{workflow['id']}/run", headers=h, json={"test": True}).json()
        assert run["status"] == "failed"
        assert expected in run["error"]

    db = db_module.SessionLocal()
    try:
        with pytest.raises(AgentRuntimeError):
            run_agent(db, agent=db.get(Agent, UUID(agent["id"])), message="x", conversation_id=UUID(alice["conversation"]))
    finally:
        db.close()


def test_foreign_workflow_version_is_never_served_or_executed(client, tenants):
    alice, bob = tenants
    base = f"/api/workspaces/{bob['ws']}"
    workflow = client.post(f"{base}/workflows", headers=bob["headers"], json={"name": "bob-flow"}).json()
    db = db_module.SessionLocal()
    try:
        row = db.get(Workflow, UUID(workflow["id"]))
        row.draft_version_id = UUID(alice["version"])
        execution = WorkflowExecution(
            workspace_id=UUID(bob["ws"]), workflow_id=row.id, workflow_version_id=UUID(alice["version"]),
            trigger_type="manual", status="queued", input={},
        )
        db.add(execution)
        db.commit()
        execution_id = execution.id
    finally:
        db.close()

    shown = client.get(f"{base}/workflows/{workflow['id']}", headers=bob["headers"]).json()
    assert shown["definition"] is None
    assert client.get(f"{base}/workflows/{workflow['id']}/export", headers=bob["headers"]).status_code == 404
    assert client.post(f"{base}/workflows/{workflow['id']}/run", headers=bob["headers"], json={"test": True}).status_code == 400

    from app.worker import process_job

    process_job({"type": "workflow", "execution_id": str(execution_id)})
    db = db_module.SessionLocal()
    try:
        stored = db.get(WorkflowExecution, execution_id)
        assert stored.status == "failed" and stored.output is None
        assert db.get(WorkflowVersion, UUID(alice["version"])).workspace_id == UUID(alice["ws"])
    finally:
        db.close()


def test_membership_roles_and_owner_protection(client, tenants):
    alice, bob = tenants
    base = f"/api/workspaces/{alice['ws']}"
    added = client.post(f"{base}/members", headers=alice["headers"], json={"email": "bob@example.com", "role": "viewer"})
    assert added.status_code == 200, added.text
    assert client.get(f"{base}/workflows", headers=bob["headers"]).status_code == 200
    assert client.post(f"{base}/workflows", headers=bob["headers"], json={"name": "x"}).status_code == 403
    assert client.post(f"{base}/members", headers=alice["headers"], json={"email": "bob@example.com", "role": "admin"}).status_code == 200
    demote = client.post(f"{base}/members", headers=bob["headers"], json={"email": "alice@example.com", "role": "viewer"})
    assert demote.status_code == 403
    updated = client.patch(base, headers=bob["headers"], json={"name": "Shared", "settings": {"timeoutSeconds": 60}})
    assert updated.status_code == 200, updated.text
    members = client.get(f"{base}/members", headers=bob["headers"]).json()
    assert {m["email"] for m in members} == {"alice@example.com", "bob@example.com"}


def _require_postgres():
    if db_module.engine.dialect.name != "postgresql":
        pytest.skip("Row-level security requires PostgreSQL")


def test_api_requests_run_under_the_restricted_role(client, tenants, monkeypatch):
    alice, _ = tenants
    from app.api import workspaces

    seen = {}

    def probe():
        return True

    original = workspaces.get_membership

    def capture(workspace_id, user, db, minimum="viewer"):
        membership = original(workspace_id, user, db, minimum)
        db.commit()
        seen["role"] = db.execute(text("select current_user")).scalar()
        seen["workspace"] = db.execute(text("select current_setting('nexus.workspace_id')")).scalar()
        return membership

    _require_postgres()
    monkeypatch.setattr(workspaces, "get_membership", capture)
    monkeypatch.setattr(workspaces, "redis_ok", probe)
    assert client.get(f"/api/workspaces/{alice['ws']}/overview", headers=alice["headers"]).status_code == 200
    assert seen == {"role": RLS_ROLE, "workspace": alice["ws"]}


def test_database_rls_hides_other_workspaces_on_every_table(client, tenants):
    _require_postgres()
    alice, bob = tenants
    with db_module.engine.connect() as connection:
        enabled = dict(connection.execute(text(
            "select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind = 'r'"
        )).all())
    assert set(db_module.Base.metadata.tables) == set(ALL_TABLES)
    assert all(enabled[table] for table in ALL_TABLES)

    db = db_module.SessionLocal()
    try:
        bind_user(db, UUID(bob["id"]))
        assert db.execute(text("select count(*) from workflows")).scalar() == 0
        assert [str(i) for i in db.execute(text("select id from users")).scalars()] == [bob["id"]]
        bind_workspace(db, UUID(bob["id"]), UUID(bob["ws"]))
        for table in WORKSPACE_TABLES:
            leaked = db.execute(text(f"select count(*) from {table} where workspace_id <> :ws"), {"ws": bob["ws"]}).scalar()
            assert leaked == 0, table
        assert db.execute(text("select count(*) from credentials")).scalar() == 0
        assert db.execute(text("update workflows set name = 'x' where id = :id"), {"id": alice["workflow"]}).rowcount == 0
        assert db.execute(text("delete from credentials where id = :id"), {"id": alice["credential"]}).rowcount == 0
        db.rollback()
        with pytest.raises(DBAPIError):
            db.execute(text(
                "insert into workspace_kv (id, workspace_id, key, value, created_at, updated_at) "
                "values (gen_random_uuid(), :ws, 'k', '{}', now(), now())"
            ), {"ws": alice["ws"]})
        db.rollback()
        with pytest.raises(DBAPIError):
            db.execute(text("update users set is_active = false"))
        db.rollback()
        # Claiming another workspace in the session context still requires membership.
        bind_workspace(db, UUID(bob["id"]), UUID(alice["ws"]))
        assert db.execute(text("select count(*) from workflows")).scalar() == 0
        assert db.execute(text("select count(*) from execution_logs")).scalar() == 0
    finally:
        db.close()

    with db_module.engine.connect() as connection:
        assert connection.execute(text("select current_user")).scalar() != RLS_ROLE
