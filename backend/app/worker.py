import time
from uuid import UUID

from croniter import croniter

from app.db import SessionLocal, utcnow
from app.engine.runtime import execute_workflow
from app.models import PollJob, ScheduledJob, Workflow, WorkflowExecution
from app.queue import dequeue, enqueue
from app.services.triggers import dispatch_executions, poll_once


def process_job(job: dict) -> None:
    db = SessionLocal()
    try:
        if job.get("type") == "workflow":
            execute_workflow(db, UUID(job["execution_id"]))
    finally:
        db.close()


def recover_unfinished_executions() -> int:
    db = SessionLocal()
    recovered = 0
    try:
        rows = (
            db.query(WorkflowExecution)
            .filter(WorkflowExecution.status.in_(["queued", "running"]))
            .all()
        )
        pending: list[str] = []
        for execution in rows:
            if execution.status == "running":
                execution.status = "queued"
            pending.append(str(execution.id))
            recovered += 1
        db.commit()
        for execution_id in pending:
            enqueue({"type": "workflow", "execution_id": execution_id})
    finally:
        db.close()
    return recovered


def tick_schedules() -> None:
    db = SessionLocal()
    try:
        now = utcnow()
        due = db.query(ScheduledJob).filter(ScheduledJob.is_active.is_(True), ScheduledJob.next_run_at <= now).all()
        pending: list[str] = []
        for job in due:
            workflow = db.get(Workflow, job.workflow_id)
            if workflow is None or workflow.published_version_id is None:
                continue
            execution = WorkflowExecution(
                workspace_id=job.workspace_id,
                workflow_id=workflow.id,
                workflow_version_id=workflow.published_version_id,
                trigger_type="schedule",
                status="queued",
                input={"scheduled": True, "cron": job.cron},
            )
            db.add(execution)
            db.flush()
            pending.append(str(execution.id))
            job.last_run_at = now
            job.next_run_at = croniter(job.cron, now).get_next(type(now))
        db.commit()
        dispatch_executions(db, pending)
    finally:
        db.close()


def tick_polls() -> None:
    db = SessionLocal()
    try:
        now = utcnow()
        due = db.query(PollJob).filter(PollJob.is_active.is_(True), PollJob.next_poll_at <= now).all()
        pending: list[str] = []
        for job in due:
            try:
                result = poll_once(db, job)
                pending.extend(result.get("executions") or [])
            except Exception as exc:
                job.last_error = str(exc)
                job.last_poll_at = now
                job.next_poll_at = now
        db.commit()
        dispatch_executions(db, pending)
    finally:
        db.close()


def main() -> None:
    recover_unfinished_executions()
    last_tick = 0.0
    while True:
        job = dequeue(timeout=2)
        if job:
            process_job(job)
        if time.time() - last_tick > 15:
            tick_schedules()
            tick_polls()
            last_tick = time.time()


if __name__ == "__main__":
    main()
