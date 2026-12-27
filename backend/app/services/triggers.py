from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.config import get_settings
from app.db import utcnow
from app.models import EventRecord, EventRegistration, PollJob, Workflow, WorkflowExecution
from app.queue import enqueue
from app.security import assert_safe_url


def _extract_items(payload: Any, items_path: str) -> list[dict[str, Any]]:
    current = payload
    if items_path:
        for part in items_path.split("."):
            if isinstance(current, dict):
                current = current.get(part)
            else:
                current = None
                break
    if current is None:
        current = payload
    if isinstance(current, list):
        items = current
    elif isinstance(current, dict):
        items = [current]
    else:
        items = [{"value": current}]
    normalized = []
    for item in items:
        normalized.append(item if isinstance(item, dict) else {"value": item})
    return normalized


def poll_once(db: Session, job: PollJob) -> dict[str, Any]:
    locked = (
        db.query(PollJob)
        .filter(PollJob.id == job.id)
        .populate_existing()
        .with_for_update()
        .one()
    )
    job = locked
    settings = get_settings()
    assert_safe_url(job.url, allow_mock=settings.nexus_allow_mock_integrations)
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        response = client.get(job.url)
    response.raise_for_status()
    try:
        payload = response.json()
    except Exception:
        payload = {"text": response.text[:4000]}
    items = _extract_items(payload, job.items_path)
    seen_list = [str(item) for item in ((job.cursor or {}).get("seen") or [])]
    seen = set(seen_list)
    fresh = []
    for item in items:
        item_id = str(item.get(job.id_field, item))
        if item_id not in seen:
            fresh.append(item)
            seen.add(item_id)
            seen_list.append(item_id)
    job.cursor = {"seen": seen_list[-500:]}
    flag_modified(job, "cursor")
    job.last_poll_at = utcnow()
    job.last_error = None
    job.next_poll_at = utcnow() + timedelta(seconds=max(5, job.interval_seconds))
    started = []
    if fresh:
        workflow = db.get(Workflow, job.workflow_id)
        if workflow and workflow.published_version_id:
            execution = WorkflowExecution(
                workspace_id=job.workspace_id,
                workflow_id=workflow.id,
                workflow_version_id=workflow.published_version_id,
                trigger_type="poll",
                status="queued",
                input={"items": fresh, "poll": True, "source": job.url},
            )
            db.add(execution)
            db.flush()
            started.append(str(execution.id))
    return {"newItems": len(fresh), "executions": started, "cursorSize": len(job.cursor.get("seen") or [])}


def dispatch_executions(db: Session, execution_ids: list[str]) -> None:
    settings = get_settings()
    for execution_id in execution_ids:
        queued = enqueue({"type": "workflow", "execution_id": execution_id})
        if settings.nexus_inline_worker or not queued:
            from uuid import UUID

            from app.engine.runtime import execute_workflow

            execute_workflow(db, UUID(execution_id))


def accept_event(
    db: Session,
    registration: EventRegistration,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
) -> EventRecord:
    if idempotency_key:
        existing = (
            db.query(EventRecord)
            .filter(EventRecord.registration_id == registration.id, EventRecord.idempotency_key == idempotency_key)
            .one_or_none()
        )
        if existing is not None:
            existing.duplicate = True
            return existing

    workflow = db.get(Workflow, registration.workflow_id)
    record = EventRecord(
        workspace_id=registration.workspace_id,
        registration_id=registration.id,
        workflow_id=registration.workflow_id,
        payload=payload,
        idempotency_key=idempotency_key,
        status="received",
    )
    db.add(record)
    db.flush()
    if workflow is None or workflow.published_version_id is None:
        record.status = "rejected"
        return record
    execution = WorkflowExecution(
        workspace_id=registration.workspace_id,
        workflow_id=workflow.id,
        workflow_version_id=workflow.published_version_id,
        trigger_type="event",
        status="queued",
        input=payload,
    )
    db.add(execution)
    db.flush()
    record.execution_id = execution.id
    record.status = "accepted"
    return record
