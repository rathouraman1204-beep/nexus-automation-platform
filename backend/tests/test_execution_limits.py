"""Sandbox cleanup, loop execution, time limits, and schedule timing."""
import subprocess
import threading
import time
from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.engine import sandbox
from app.engine.sandbox import SandboxError, run_python
from app.models import ApprovalRequest, ScheduledJob, WorkflowExecution

LOOP_FOREVER = "while True:\n    pass"


def _definition(nodes, connections, **settings):
    return {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Limits",
        "nodes": [
            {"id": key, "type": kind, "name": key, "position": {"x": index * 200, "y": 0}, "parameters": parameters}
            for index, (key, kind, parameters) in enumerate(nodes)
        ],
        "connections": [
            {"id": str(index), "source": source, "sourceHandle": handle, "target": target}
            for index, (source, handle, target) in enumerate(connections)
        ],
        "settings": settings,
    }


def _run(client, definition, payload=None):
    base = f"/api/workspaces/{client.workspace_id}"
    created = client.post(f"{base}/workflows", json={"name": "Limits", "definition": definition})
    assert created.status_code == 200, created.text
    run = client.post(f"{base}/workflows/{created.json()['id']}/run", json={"test": True, "input": payload or {}})
    assert run.status_code == 200, run.text
    return client.get(f"{base}/executions/{run.json()['id']}").json()


def _sandbox_containers():
    listed = subprocess.run(
        [sandbox._runtime(), "ps", "--all", "--filter", f"ancestor={get_settings().nexus_code_image}", "--format", "{{.Names}}"],
        capture_output=True, check=True, text=True,
    )
    return listed.stdout.split()


def test_timed_out_code_leaves_no_container(monkeypatch):
    monkeypatch.setattr(sandbox, "STARTUP_GRACE_SECONDS", 3, raising=False)
    with pytest.raises(SandboxError, match="timed out"):
        run_python(LOOP_FOREVER, [], timeout=1)
    assert _sandbox_containers() == []


def test_runaway_output_is_stopped_while_streaming():
    for code in (
        "while True:\n    print('x' * 1000)",
        "output_items = ['x' * 1000] * 5000",
    ):
        started = time.monotonic()
        with pytest.raises(SandboxError, match="size limit"):
            run_python(code, [], timeout=30)
        assert time.monotonic() - started < 25
        assert _sandbox_containers() == []


def test_print_does_not_corrupt_the_result_and_large_input_is_accepted():
    items = [{"json": {"value": "y" * 1000}} for _ in range(150)]
    result = run_python("print('debug')\noutput_items = [{'json': {'n': len(items)}}]", items)
    assert result == [{"json": {"n": 150}}]


def test_cancelling_an_execution_stops_its_container(auth_client):
    base = f"/api/workspaces/{auth_client.workspace_id}"
    definition = _definition(
        [("t", "trigger.manual", {}), ("c", "code.python", {"code": LOOP_FOREVER, "timeoutSeconds": 60})], [("t", "main", "c")]
    )
    workflow = auth_client.post(f"{base}/workflows", json={"name": "Cancel", "definition": definition}).json()
    db = SessionLocal()
    try:
        execution = WorkflowExecution(
            workspace_id=UUID(auth_client.workspace_id), workflow_id=UUID(workflow["id"]),
            workflow_version_id=UUID(workflow["draftVersionId"]), trigger_type="manual", status="queued", input={},
        )
        db.add(execution)
        db.commit()
        execution_id = execution.id
    finally:
        db.close()

    from app.worker import process_job

    thread = threading.Thread(target=process_job, args=({"type": "workflow", "execution_id": str(execution_id)},), daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not _sandbox_containers():
        time.sleep(0.2)
    assert _sandbox_containers()
    assert auth_client.post(f"{base}/executions/{execution_id}/cancel").status_code == 200
    thread.join(20)
    assert not thread.is_alive()
    assert _sandbox_containers() == []
    detail = auth_client.get(f"{base}/executions/{execution_id}").json()
    assert detail["status"] == "cancelled"
    assert {node["nodeKey"]: node["status"] for node in detail["nodes"]}["c"] == "cancelled"


def test_workflow_time_limit_is_enforced(auth_client):
    detail = _run(auth_client, _definition(
        [("t", "trigger.manual", {}), ("w", "util.wait", {"seconds": 1.2}), ("o", "util.output", {})],
        [("t", "main", "w"), ("w", "main", "o")], timeoutSeconds=1,
    ))
    assert detail["status"] == "failed"
    assert detail["error"] == "Execution timed out after 1 seconds"
    assert "o" not in {node["nodeKey"] for node in detail["nodes"]}


ROWS = {"rows": [{"n": 1}, {"n": 2}, {"n": 3}]}


def _loop_definition(body, connections, **settings):
    return _definition(
        [("t", "trigger.manual", {}), ("i", "transform.iterate", {"field": "rows"}), ("l", "logic.loop", {}), *body, ("o", "util.output", {})],
        [("t", "main", "i"), ("i", "main", "l"), ("l", "done", "o"), *connections], **settings,
    )


def test_loop_runs_its_body_once_per_item_then_continues(auth_client):
    detail = _run(auth_client, _loop_definition([("b", "util.log", {"message": "pass"})], [("l", "loop", "b")]), ROWS)
    assert detail["status"] == "succeeded", detail["error"]
    assert [log["message"] for log in detail["logs"]].count("pass") == 3
    assert [item["json"]["result"]["n"] for item in detail["output"]["items"]] == [1, 2, 3]


def test_loop_collects_results_connected_back_to_it(auth_client):
    body = [("b", "transform.set", {"values": {"seen": True}})]
    detail = _run(auth_client, _loop_definition(body, [("l", "loop", "b"), ("b", "main", "l")]), ROWS)
    assert detail["status"] == "succeeded", detail["error"]
    assert [item["json"]["result"] for item in detail["output"]["items"]] == [{"n": n, "seen": True} for n in (1, 2, 3)]


def test_nested_loops_finish(auth_client):
    body = [("m", "logic.loop", {}), ("b", "util.log", {"message": "inner"}), ("e", "util.log", {"message": "outer"})]
    detail = _run(auth_client, _loop_definition(body, [("l", "loop", "m"), ("m", "loop", "b"), ("m", "done", "e")]), ROWS)
    assert detail["status"] == "succeeded", detail["error"]
    messages = [log["message"] for log in detail["logs"]]
    assert (messages.count("inner"), messages.count("outer")) == (3, 3)


def test_approval_inside_a_loop_is_requested_for_every_item(auth_client):
    base = f"/api/workspaces/{auth_client.workspace_id}"
    body = [("a", "util.approval", {"message": "ok?"}), ("b", "util.log", {"message": "approved"})]
    detail = _run(auth_client, _loop_definition(body, [("l", "loop", "a"), ("a", "main", "b")]), ROWS)
    for count in (1, 2, 3):
        assert detail["status"] == "waiting", detail
        pending = [item for item in auth_client.get(f"{base}/approvals").json() if item["status"] == "pending"]
        assert [item["payload"]["items"][0]["json"]["n"] for item in pending] == [count]
        assert auth_client.post(f"{base}/approvals/{pending[0]['id']}/approved").status_code == 200
        detail = auth_client.get(f"{base}/executions/{detail['id']}").json()
        assert [log["message"] for log in detail["logs"]].count("approved") == count
    assert detail["status"] == "succeeded", detail["error"]
    db = SessionLocal()
    try:
        assert db.query(ApprovalRequest).count() == 3
    finally:
        db.close()


def test_due_schedule_starts_the_workflow_once(auth_client):
    from app.db import utcnow
    from app.worker import tick_schedules

    base = f"/api/workspaces/{auth_client.workspace_id}"
    definition = _definition([("s", "trigger.schedule", {"cron": "0 9 * * *"}), ("o", "util.output", {})], [("s", "main", "o")])
    created = auth_client.post(f"{base}/workflows", json={"name": "Scheduled", "definition": definition})
    assert created.status_code == 200, created.text
    assert auth_client.post(f"{base}/workflows/{created.json()['id']}/publish").status_code == 200
    db = SessionLocal()
    try:
        db.query(ScheduledJob).one().next_run_at = utcnow()
        db.commit()
    finally:
        db.close()
    tick_schedules()
    tick_schedules()
    runs = auth_client.get(f"{base}/executions").json()
    assert [(run["triggerType"], run["status"]) for run in runs] == [("schedule", "succeeded")]


def test_generated_schedule_is_a_valid_inactive_draft(auth_client):
    base = f"/api/workspaces/{auth_client.workspace_id}"
    generated = auth_client.post(f"{base}/workflows/generate", json={"prompt": "Every hour, write a log message", "provider": "local"})
    assert generated.status_code == 200, generated.text
    assert generated.json()["definition"]["nodes"][0]["type"] == "trigger.schedule"
    assert generated.json()["workflow"]["status"] == "draft"
    db = SessionLocal()
    try:
        assert db.query(ScheduledJob).count() == 0
    finally:
        db.close()


def test_schedules_use_the_workflow_timezone(auth_client):
    from app.services.triggers import next_schedule_time

    after = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    assert next_schedule_time("0 9 * * *", "UTC", after) == datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)
    assert next_schedule_time("0 9 * * *", "Asia/Kolkata", after) == datetime(2026, 12, 28, 3, 30, tzinfo=timezone.utc)

    base = f"/api/workspaces/{auth_client.workspace_id}/workflows"
    nodes = [("s", "trigger.schedule", {"cron": "0 9 * * *"}), ("o", "util.output", {})]
    good = auth_client.post(base, json={"name": "S", "definition": _definition(nodes, [("s", "main", "o")], timezone="Asia/Kolkata")}).json()
    assert auth_client.post(f"{base}/{good['id']}/publish").status_code == 200
    db = SessionLocal()
    try:
        due = db.query(ScheduledJob).one().next_run_at
        assert (due.hour, due.minute) == (3, 30)
    finally:
        db.close()
    bad = auth_client.post(base, json={"name": "S", "definition": _definition(nodes, [("s", "main", "o")], timezone="Mars/Base")}).json()
    rejected = auth_client.post(f"{base}/{bad['id']}/publish")
    assert (rejected.status_code, rejected.json()["detail"]) == (400, "Invalid schedule timezone")

    assert auth_client.delete(f"{base}/{good['id']}").status_code == 200
    db = SessionLocal()
    try:
        assert db.query(ScheduledJob).count() == 0
    finally:
        db.close()
