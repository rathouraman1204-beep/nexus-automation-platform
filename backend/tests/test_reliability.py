import hashlib
import os
import threading
from uuid import UUID

import pytest

from app.db import SessionLocal
from app.models import EventRecord, EventRegistration, PollJob, WorkflowExecution
from app.queue import dequeue
from app.services.triggers import accept_event
from app.worker import process_job, recover_unfinished_executions


def _postgres_configured() -> bool:
    return os.environ.get("DATABASE_URL", "").startswith("postgresql")


def _publish(auth_client, name, definition):
    created = auth_client.post(
        f"/api/workspaces/{auth_client.workspace_id}/workflows",
        json={"name": name, "definition": definition},
    )
    assert created.status_code == 200, created.text
    workflow_id = created.json()["id"]
    published = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/publish")
    assert published.status_code == 200, published.text
    return workflow_id


def _event_definition():
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Event reliability",
        "nodes": [
            {"id": "t", "type": "trigger.event", "name": "Event", "position": {"x": 0, "y": 0}, "parameters": {}},
            {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 200, "y": 0}, "parameters": {}},
        ],
        "connections": [{"id": "1", "source": "t", "target": "o"}],
        "settings": {},
    }


def _poll_definition(url: str, id_field: str = "id", items_path: str = "items"):
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Poll reliability",
        "nodes": [
            {
                "id": "t",
                "type": "trigger.poll",
                "name": "Poll",
                "position": {"x": 0, "y": 0},
                "parameters": {"url": url, "intervalSeconds": 5, "itemsPath": items_path, "idField": id_field},
            },
            {"id": "o", "type": "util.output", "name": "Result", "position": {"x": 200, "y": 0}, "parameters": {}},
        ],
        "connections": [{"id": "1", "source": "t", "target": "o"}],
        "settings": {},
    }


def test_duplicate_events_do_not_start_a_second_execution(auth_client):
    workflow_id = _publish(auth_client, "Event reliability", _event_definition())
    info = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/triggers")
    token = info.json()["event"]["url"].rsplit("/", 1)[-1]
    first = auth_client.post(f"/events/{token}", json={"id": "evt-dup", "value": 1}, headers={"Idempotency-Key": "evt-dup"})
    second = auth_client.post(f"/events/{token}", json={"id": "evt-dup", "value": 1}, headers={"Idempotency-Key": "evt-dup"})
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["duplicate"] is True
    assert second.json()["executionId"] == first.json()["executionId"]
    db = SessionLocal()
    try:
        assert db.query(EventRecord).filter(EventRecord.idempotency_key == "evt-dup").count() == 1
        assert db.query(WorkflowExecution).filter(WorkflowExecution.workflow_id == UUID(workflow_id)).count() == 1
    finally:
        db.close()


def test_unusual_idempotency_keys_are_stored_without_errors_or_collisions(auth_client):
    workflow_id = _publish(auth_client, "Event keys", _event_definition())
    info = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/triggers")
    token = info.json()["event"]["url"].rsplit("/", 1)[-1]
    long_key = "k" * 200 + "a"
    hashed = "sha256:" + hashlib.sha256(long_key.encode()).hexdigest()
    # The last two match in their first 200 characters or equal another key's stored hash.
    keys = ["k" * 200, long_key, "k" * 200 + "b", "k" * 5000, hashed]
    executions = set()
    for key in keys:
        first = auth_client.post(f"/events/{token}", json={"value": 1}, headers={"Idempotency-Key": key})
        again = auth_client.post(f"/events/{token}", json={"value": 1}, headers={"Idempotency-Key": key})
        assert first.status_code == 200, first.text
        assert first.json()["duplicate"] is False
        assert again.json()["duplicate"] is True
        assert again.json()["executionId"] == first.json()["executionId"]
        executions.add(first.json()["executionId"])
    assert len(executions) == len(keys)
    for body in (b'{"id": "' + b"z" * 300 + b'"}', b'{"id": "a\\u0000b"}', b'{"id": "\\ud800"}'):
        first, again = (auth_client.post(f"/events/{token}", content=body) for _ in range(2))
        assert first.status_code == 200, first.text
        assert again.json()["duplicate"] is True


def test_worker_consumes_recovered_queued_execution(auth_client):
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

    while dequeue(timeout=1):
        pass
    recovered = recover_unfinished_executions()
    assert recovered >= 1
    job = None
    for _ in range(10):
        job = dequeue(timeout=1)
        if job and job.get("execution_id") == str(execution_id):
            break
    assert job is not None
    assert job["execution_id"] == str(execution_id)
    process_job(job)

    db = SessionLocal()
    try:
        row = db.get(WorkflowExecution, execution_id)
        assert row is not None
        assert row.status == "succeeded"
    finally:
        db.close()


def test_poll_cursor_is_ordered_and_committed_before_dispatch(auth_client, monkeypatch):
    workflow_id = _publish(
        auth_client,
        "Poll order",
        _poll_definition("http://127.0.0.1:8099/generic/poll"),
    )
    observed = {}

    def watching_enqueue(job):
        db = SessionLocal()
        try:
            row = db.get(WorkflowExecution, UUID(job["execution_id"]))
            observed["committed"] = row is not None
            observed["status"] = row.status if row else None
        finally:
            db.close()
        return True

    monkeypatch.setattr("app.services.triggers.enqueue", watching_enqueue)
    monkeypatch.setattr("app.queue.enqueue", watching_enqueue)
    first = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    assert first.status_code == 200, first.text
    assert observed.get("committed") is True
    db = SessionLocal()
    try:
        job = db.query(PollJob).filter(PollJob.workflow_id == UUID(workflow_id)).one()
        seen = (job.cursor or {}).get("seen") or []
        assert seen == sorted(seen, key=seen.index)
        assert seen[0] == "evt-1"
    finally:
        db.close()


def test_poll_failure_does_not_advance_cursor_and_later_recovers(auth_client):
    workflow_id = _publish(
        auth_client,
        "Poll failure",
        _poll_definition("http://127.0.0.1:8099/generic/fail"),
    )
    failed = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    assert failed.status_code == 200, failed.text
    assert "error" in failed.json()["results"][0]
    db = SessionLocal()
    try:
        job = db.query(PollJob).filter(PollJob.workflow_id == UUID(workflow_id)).one()
        assert (job.cursor or {}).get("seen") in (None, [])
        assert job.last_error
        job.url = "http://127.0.0.1:8099/generic/poll"
        db.commit()
    finally:
        db.close()
    recovered = auth_client.post(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/poll")
    assert recovered.json()["results"][0]["newItems"] >= 1
    db = SessionLocal()
    try:
        job = db.query(PollJob).filter(PollJob.workflow_id == UUID(workflow_id)).one()
        assert (job.cursor or {}).get("seen")
        runs = db.query(WorkflowExecution).filter(WorkflowExecution.workflow_id == UUID(workflow_id)).all()
        assert any(run.status == "succeeded" for run in runs)
    finally:
        db.close()


@pytest.mark.skipif(
    not _postgres_configured(),
    reason="Concurrent polling lock test requires PostgreSQL",
)
def test_concurrent_polling_on_postgres_does_not_duplicate_items(auth_client):
    workflow_id = _publish(
        auth_client,
        "Poll concurrent",
        _poll_definition("http://127.0.0.1:8099/generic/health", id_field="ok", items_path=""),
    )
    from app.services.triggers import poll_once

    results = []

    def run_poll():
        db = SessionLocal()
        try:
            job = db.query(PollJob).filter(PollJob.workflow_id == UUID(workflow_id)).one()
            outcome = poll_once(db, job)
            db.commit()
            db.refresh(job)
            outcome["cursor"] = list((job.cursor or {}).get("seen") or [])
            results.append(outcome)
        finally:
            db.close()

    threads = [threading.Thread(target=run_poll) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    new_counts = [item.get("newItems") for item in results]
    assert sorted(new_counts) == [0, 1], results
    db = SessionLocal()
    try:
        runs = db.query(WorkflowExecution).filter(WorkflowExecution.workflow_id == UUID(workflow_id)).all()
        assert len(runs) == 1
    finally:
        db.close()


@pytest.mark.skipif(
    not _postgres_configured(),
    reason="Concurrent event idempotency test requires PostgreSQL",
)
def test_concurrent_event_idempotency_on_postgres_returns_original_execution(auth_client):
    workflow_id = _publish(auth_client, "Event concurrent", _event_definition())
    info = auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows/{workflow_id}/triggers")
    token = info.json()["event"]["url"].rsplit("/", 1)[-1]
    db = SessionLocal()
    try:
        registration_id = db.query(EventRegistration).filter(EventRegistration.path_token == token).one().id
    finally:
        db.close()

    barrier = threading.Barrier(4)
    results = []
    errors = []

    def accept_once():
        session = SessionLocal()
        try:
            registration = session.get(EventRegistration, registration_id)
            barrier.wait(timeout=10)
            record = accept_event(
                session,
                registration,
                {"id": "evt-concurrent", "value": 1},
                idempotency_key="evt-concurrent",
            )
            session.commit()
            results.append(
                {
                    "eventId": str(record.id),
                    "executionId": str(record.execution_id) if record.execution_id else None,
                    "status": record.status,
                    "duplicate": bool(getattr(record, "duplicate", False)),
                }
            )
        except Exception as exc:
            session.rollback()
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=accept_once) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(results) == 4
    execution_ids = {item["executionId"] for item in results}
    event_ids = {item["eventId"] for item in results}
    assert None not in execution_ids
    assert len(execution_ids) == 1
    assert len(event_ids) == 1
    assert sum(1 for item in results if item["duplicate"] is False) == 1
    assert sum(1 for item in results if item["duplicate"] is True) == 3
    assert all(item["status"] == "accepted" for item in results)

    db = SessionLocal()
    try:
        events = db.query(EventRecord).filter(EventRecord.idempotency_key == "evt-concurrent").all()
        runs = db.query(WorkflowExecution).filter(WorkflowExecution.workflow_id == UUID(workflow_id)).all()
        assert len(events) == 1
        assert len(runs) == 1
        assert str(events[0].execution_id) == next(iter(execution_ids))
        assert str(runs[0].id) == next(iter(execution_ids))
    finally:
        db.close()
