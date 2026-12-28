import logging
import signal
import threading
import time
from datetime import timedelta
from uuid import UUID, uuid4

from app.db import SessionLocal, utcnow
from app.engine.runtime import execute_workflow
from app.models import PollJob, ScheduledJob, Workflow, WorkflowExecution
from app.config import get_settings
from app.logging_setup import configure_logging, log_event
from app.queue import (
    acquire_worker_lock,
    clear_worker_heartbeat,
    dequeue,
    enqueue,
    queue_depth,
    record_worker_heartbeat,
    redis_ok,
    refresh_worker_lock,
    release_worker_lock,
    run_inline,
)
from app.rls import bind_system_workspace
from app.services.triggers import next_schedule_time, poll_once

logger = logging.getLogger("nexus.worker")


def process_job(job: dict) -> None:
    db = SessionLocal()
    try:
        if job.get("type") == "workflow":
            execution = db.get(WorkflowExecution, UUID(job["execution_id"]))
            if execution is None:
                return
            bind_system_workspace(db, execution.workspace_id)
            try:
                execute_workflow(db, execution.id)
            except Exception as exc:
                db.rollback()
                failed = db.get(WorkflowExecution, UUID(job["execution_id"]))
                if failed is not None and failed.status in {"queued", "running"}:
                    failed.status = "failed"
                    failed.error = f"Worker error: {type(exc).__name__}"
                    failed.finished_at = utcnow()
                    db.commit()
                raise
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
            if workflow is None or workflow.workspace_id != job.workspace_id or workflow.published_version_id is None:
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
            try:
                job.next_run_at = next_schedule_time(job.cron, job.timezone, now)
            except (OSError, ValueError, KeyError):
                job.next_run_at = next_schedule_time(job.cron, "UTC", now)
        db.commit()
        _dispatch_scoped(pending)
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
        _dispatch_scoped(pending)
    finally:
        db.close()


def _dispatch_scoped(execution_ids: list[str]) -> None:
    for execution_id in execution_ids:
        job = {"type": "workflow", "execution_id": execution_id}
        queued = enqueue(job)
        if run_inline(queued):
            process_job(job)


def requeue_stranded_executions(older_than_seconds: int = 60) -> int:
    """Requeue executions left queued in the database while the Redis queue is empty."""
    if queue_depth() > 0:
        return 0
    db = SessionLocal()
    try:
        cutoff = utcnow() - timedelta(seconds=older_than_seconds)
        rows = (
            db.query(WorkflowExecution.id)
            .filter(WorkflowExecution.status == "queued", WorkflowExecution.created_at <= cutoff)
            .limit(100)
            .all()
        )
        ids = [str(row.id) for row in rows]
    finally:
        db.close()
    return sum(1 for execution_id in ids if enqueue({"type": "workflow", "execution_id": execution_id}))


def schema_errors(engine) -> list[str]:
    """Report why the schema is not ready for a worker outside production."""
    from sqlalchemy import inspect, text

    from app.db import Base

    tables = set(inspect(engine).get_table_names())
    if "alembic_version" in tables:
        from app.deploy import head_revision

        with engine.connect() as connection:
            current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
        if current != head_revision():
            return ["Database migrations are not up to date"]
    if not set(Base.metadata.tables) <= tables:
        return ["Database migrations have not been applied"]
    return []


def prepare_database(stop: threading.Event, wait_seconds: int = 300) -> bool:
    from app import db as db_module
    from app.rls import ensure_rls

    from app.deploy import config_errors, runtime_errors

    production = get_settings().is_production
    if production:
        errors = config_errors()
        if errors:
            raise RuntimeError("Invalid worker configuration: " + "; ".join(errors))
    check = runtime_errors if production else schema_errors
    deadline = time.monotonic() + wait_seconds
    while not stop.is_set():
        try:
            errors = check(db_module.engine)
            if not redis_ok():
                errors.append("Redis is unreachable")
        except Exception as exc:
            errors = [f"Database is unreachable ({type(exc).__name__})"]
        if not errors:
            if not production:
                ensure_rls(db_module.engine)
            return True
        if time.monotonic() >= deadline:
            raise RuntimeError("Worker dependencies are not ready: " + "; ".join(errors))
        log_event(logger, "waiting for dependencies", logging.WARNING, reason="; ".join(errors))
        stop.wait(5)
    return False


class _Progress:
    def __init__(self) -> None:
        self.state = "polling"
        self.at = time.monotonic()

    def mark(self, state: str) -> None:
        changed = state != self.state
        self.state = state
        self.at = time.monotonic()
        if changed:
            record_worker_heartbeat(state)

    def beat(self) -> None:
        # Keep reporting a running job, but let an idle loop that stopped polling expire.
        if self.state == "busy" or time.monotonic() - self.at < 60:
            record_worker_heartbeat(self.state)


def _heartbeat(owner: str, done: threading.Event, stop: threading.Event, progress: _Progress) -> None:
    while not done.wait(15):
        try:
            if not refresh_worker_lock(owner):
                log_event(logger, "worker lock lost", logging.ERROR)
                stop.set()
                return
            progress.beat()
        except Exception as exc:
            log_event(logger, "worker heartbeat failed", logging.WARNING, error=type(exc).__name__)


def run(stop: threading.Event) -> None:
    if not prepare_database(stop):
        return
    owner = uuid4().hex
    # Only one worker recovers and consumes jobs, which keeps overlapping deploys safe.
    while not stop.is_set():
        try:
            if acquire_worker_lock(owner):
                break
        except Exception as exc:
            log_event(logger, "redis unavailable", logging.WARNING, error=type(exc).__name__)
        stop.wait(2)
    if stop.is_set():
        release_worker_lock(owner)
        return

    done = threading.Event()
    progress = _Progress()
    record_worker_heartbeat()
    heartbeat = threading.Thread(target=_heartbeat, args=(owner, done, stop, progress), daemon=True)
    heartbeat.start()
    try:
        progress.mark("busy")
        recovered = recover_unfinished_executions()
        log_event(logger, "worker started", recovered=recovered)
        last_tick = 0.0
        while not stop.is_set():
            try:
                progress.mark("polling")
                job = dequeue(timeout=2)
                if job:
                    if stop.is_set():
                        enqueue(job)
                        break
                    started = time.monotonic()
                    progress.mark("busy")
                    process_job(job)
                    log_event(logger, "job finished", execution_id=job.get("execution_id"), duration_ms=round((time.monotonic() - started) * 1000))
                elif not redis_ok():
                    stop.wait(2)
                if time.time() - last_tick > 15 and not stop.is_set():
                    progress.mark("busy")
                    tick_schedules()
                    tick_polls()
                    stranded = requeue_stranded_executions()
                    if stranded:
                        log_event(logger, "requeued stranded executions", count=stranded)
                    last_tick = time.time()
            except Exception as exc:
                log_event(logger, "worker iteration failed", logging.ERROR, error=type(exc).__name__)
                stop.wait(2)
    finally:
        done.set()
        heartbeat.join(5)
        clear_worker_heartbeat(owner)
        release_worker_lock(owner)
        log_event(logger, "worker stopped")


def main() -> None:
    configure_logging("worker")
    stop = threading.Event()

    def shutdown(signum, _frame):
        log_event(logger, "shutdown requested", signal=signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    run(stop)


if __name__ == "__main__":
    main()
