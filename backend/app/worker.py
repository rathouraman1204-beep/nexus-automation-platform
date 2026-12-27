import time
from uuid import UUID

from croniter import croniter

from app.db import SessionLocal, utcnow
from app.engine.runtime import execute_workflow
from app.models import ScheduledJob, Workflow, WorkflowExecution
from app.queue import dequeue, enqueue


def process_job(job: dict) -> None:
    db = SessionLocal()
    try:
        if job.get("type") == "workflow":
            execute_workflow(db, UUID(job["execution_id"]))
    finally:
        db.close()


def tick_schedules() -> None:
    db = SessionLocal()
    try:
        now = utcnow()
        due = db.query(ScheduledJob).filter(ScheduledJob.is_active.is_(True), ScheduledJob.next_run_at <= now).all()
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
            enqueue({"type": "workflow", "execution_id": str(execution.id)})
            job.last_run_at = now
            job.next_run_at = croniter(job.cron, now).get_next(type(now))
        db.commit()
    finally:
        db.close()


def main() -> None:
    last_tick = 0.0
    while True:
        job = dequeue(timeout=2)
        if job:
            process_job(job)
        if time.time() - last_tick > 15:
            tick_schedules()
            last_tick = time.time()


if __name__ == "__main__":
    main()
