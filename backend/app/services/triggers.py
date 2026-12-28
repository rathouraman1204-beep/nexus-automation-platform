from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from croniter import croniter
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.config import get_settings
from app.db import new_id, utcnow
from app.models import EventRecord, EventRegistration, PollJob, Workflow, WorkflowExecution
from app.queue import enqueue, run_inline
from app.security import assert_safe_url


IDEMPOTENCY_KEY_MAX = 200
_HASHED_KEY_PREFIX = "sha256:"


def normalize_idempotency_key(key: str | None) -> str | None:
    """Return a key that fits the column. Keys that cannot be stored as sent are hashed."""
    if not key:
        return None
    encoded = key.encode("utf-8", "surrogatepass")
    storable = len(key) <= IDEMPOTENCY_KEY_MAX and "\x00" not in key and encoded.decode("utf-8", "replace") == key
    # The prefix is reserved so a short key can never equal the hash of a long one.
    if storable and not key.startswith(_HASHED_KEY_PREFIX):
        return key
    return _HASHED_KEY_PREFIX + hashlib.sha256(encoded).hexdigest()


def next_schedule_time(cron: str, timezone_name: str | None, after: datetime) -> datetime:
    """Next run in UTC for a cron expression read in the workflow's timezone."""
    name = timezone_name or "UTC"
    zone = timezone.utc if name == "UTC" else ZoneInfo(name)
    return croniter(cron, after.astimezone(zone)).get_next(datetime).astimezone(timezone.utc)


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
        if workflow and workflow.workspace_id == job.workspace_id and workflow.published_version_id:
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
    for execution_id in execution_ids:
        queued = enqueue({"type": "workflow", "execution_id": execution_id})
        if run_inline(queued):
            from uuid import UUID

            from app.engine.runtime import execute_workflow

            execute_workflow(db, UUID(execution_id))


def _event_by_idempotency_key(db: Session, registration_id, idempotency_key: str) -> EventRecord | None:
    return (
        db.query(EventRecord)
        .filter(
            EventRecord.registration_id == registration_id,
            EventRecord.idempotency_key == idempotency_key,
        )
        .populate_existing()
        .one_or_none()
    )


def _mark_duplicate(record: EventRecord) -> EventRecord:
    record.duplicate = True
    return record


def _claim_event_record(db: Session, record: EventRecord) -> EventRecord | None:
    """Insert the event row. Return None when this idempotency key is already stored."""
    values = {
        "id": record.id,
        "workspace_id": record.workspace_id,
        "registration_id": record.registration_id,
        "workflow_id": record.workflow_id,
        "execution_id": record.execution_id,
        "payload": record.payload,
        "idempotency_key": record.idempotency_key,
        "status": record.status,
        "created_at": record.created_at or utcnow(),
    }
    dialect = db.get_bind().dialect.name
    if record.idempotency_key and dialect in {"postgresql", "sqlite"}:
        insert = postgresql_insert if dialect == "postgresql" else sqlite_insert
        statement = (
            insert(EventRecord)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["registration_id", "idempotency_key"])
        )
        db.execute(statement)
        db.flush()
        return db.get(EventRecord, record.id)

    db.add(record)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if record.idempotency_key and _event_by_idempotency_key(db, record.registration_id, record.idempotency_key):
            return None
        raise
    return record


def accept_event(
    db: Session,
    registration: EventRegistration,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
) -> EventRecord:
    idempotency_key = normalize_idempotency_key(idempotency_key)
    if idempotency_key:
        existing = _event_by_idempotency_key(db, registration.id, idempotency_key)
        if existing is not None:
            return _mark_duplicate(existing)

    workflow = db.get(Workflow, registration.workflow_id)
    record = EventRecord(
        id=new_id(),
        workspace_id=registration.workspace_id,
        registration_id=registration.id,
        workflow_id=registration.workflow_id,
        payload=payload,
        idempotency_key=idempotency_key,
        status="received",
        created_at=utcnow(),
    )
    stored = _claim_event_record(db, record)
    if stored is None:
        if not idempotency_key:
            raise RuntimeError("Event insert conflicted without an idempotency key")
        existing = _event_by_idempotency_key(db, registration.id, idempotency_key)
        if existing is None:
            raise RuntimeError("Event idempotency conflict did not leave a stored event")
        return _mark_duplicate(existing)

    record = stored
    if workflow is None or workflow.workspace_id != registration.workspace_id or workflow.published_version_id is None:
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
