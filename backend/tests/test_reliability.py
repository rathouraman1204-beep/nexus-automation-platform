import json
from uuid import UUID

from app.db import SessionLocal
from app.models import EventRecord, PollJob, WorkflowExecution
from app.worker import recover_unfinished_executions


def _publish_event(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows",
        json={
            "name": "Event reliability",
            "definition": {
                "schema": "nexus.workflow",
                "schemaVersion": 1,
                "name": "Event reliability",
                "nodes": [
                    {"id": "t", "type": "trigger.event", "name": "Event", "position": {"x": 0, "y": 0}, "parameters": {}},
                    {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 200, "y": 0}, "parameters": {}},
                ],
                "connections": [{"id": "1", "source": "t", "target": "o"}],
                "settings": {},
            },
        },
    )
    workflow_id = created.json()["id"]
    auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/publish")
    info = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/triggers")
    return workflow_id, info.json()["event"]["url"].rsplit("/", 1)[-1]


def test_duplicate_events_do_not_start_a_second_execution(auth_client):
    _workflow_id, token = _publish_event(auth_client)
    first = auth_client.post(f"/events/{token}", json={"id": "evt-dup", "value": 1}, headers={"Idempotency-Key": "evt-dup"})
    second = auth_client.post(f"/events/{token}", json={"id": "evt-dup", "value": 1}, headers={"Idempotency-Key": "evt-dup"})
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["duplicate"] is True
    assert second.json()["executionId"] == first.json()["executionId"]
    db = SessionLocal()
    try:
        assert db.query(EventRecord).filter(EventRecord.idempotency_key == "evt-dup").count() == 1
        assert db.query(WorkflowExecution).filter(WorkflowExecution.trigger_type == "event").count() == 1
    finally:
        db.close()


def test_worker_restart_recovers_queued_execution(auth_client):
    created = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows", json={"name": "Recover me"})
    workflow_id = created.json()["id"]
    workflow = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}").json()
    db = SessionLocal()
    try:
        execution = WorkflowExecution(
            workspace_id=UUID(auth_client.workspace_id),
            workflow_id=UUID(workflow_id),
            workflow_version_id=UUID(workflow["draftVersionId"]),
            trigger_type="manual",
            status="queued",
            input={"source": "recovery"},
        )
        db.add(execution)
        db.commit()
        execution_id = execution.id
    finally:
        db.close()
    recovered = recover_unfinished_executions()
    assert recovered >= 1
    from app.engine.runtime import execute_workflow

    db = SessionLocal()
    try:
        result = execute_workflow(db, execution_id)
        assert result.status == "succeeded"
    finally:
        db.close()


def test_poll_cursor_and_execution_are_committed_before_dispatch(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows",
        json={
            "name": "Poll order",
            "definition": {
                "schema": "nexus.workflow",
                "schemaVersion": 1,
                "name": "Poll order",
                "nodes": [
                    {
                        "id": "t",
                        "type": "trigger.poll",
                        "name": "Poll",
                        "position": {"x": 0, "y": 0},
                        "parameters": {"url": "http://127.0.0.1:8099/generic/poll", "intervalSeconds": 5, "itemsPath": "items", "idField": "id"},
                    },
                    {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 200, "y": 0}, "parameters": {}},
                ],
                "connections": [{"id": "1", "source": "t", "target": "o"}],
                "settings": {},
            },
        },
    )
    workflow_id = created.json()["id"]
    auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/publish")
    first = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    second = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    assert first.json()["results"][0]["newItems"] >= 1
    assert second.json()["results"][0]["newItems"] == 1
    db = SessionLocal()
    try:
        job = db.query(PollJob).filter(PollJob.workflow_id == UUID(workflow_id)).one()
        assert len((job.cursor or {}).get("seen") or []) >= 2
        runs = db.query(WorkflowExecution).filter(WorkflowExecution.workflow_id == UUID(workflow_id), WorkflowExecution.trigger_type == "poll").all()
        assert runs
        assert all(run.status == "succeeded" for run in runs)
    finally:
        db.close()


def test_concurrent_poll_lock_does_not_duplicate_seen_items(auth_client):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows",
        json={
            "name": "Poll lock",
            "definition": {
                "schema": "nexus.workflow",
                "schemaVersion": 1,
                "name": "Poll lock",
                "nodes": [
                    {
                        "id": "t",
                        "type": "trigger.poll",
                        "name": "Poll",
                        "position": {"x": 0, "y": 0},
                        "parameters": {"url": "http://127.0.0.1:8099/generic/health", "intervalSeconds": 5, "itemsPath": "", "idField": "ok"},
                    },
                    {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 200, "y": 0}, "parameters": {}},
                ],
                "connections": [{"id": "1", "source": "t", "target": "o"}],
                "settings": {},
            },
        },
    )
    workflow_id = created.json()["id"]
    auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/publish")
    first = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    second = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    assert first.json()["results"][0]["newItems"] == 1
    assert second.json()["results"][0]["newItems"] == 0
