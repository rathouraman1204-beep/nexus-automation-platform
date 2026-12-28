import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import EventRegistration, WebhookRegistration, Workflow, WorkflowExecution
from app.queue import enqueue, run_inline
from app.rate_limit import enforce_rate_limit
from app.rls import bind_system_workspace
from app.security import decrypt_payload, verify_hmac
from app.services.triggers import accept_event

router = APIRouter(tags=["hooks"])


def _webhook_secret(hook: WebhookRegistration) -> str:
    secret = None
    if hook.encrypted_secret:
        try:
            secret = decrypt_payload(hook.encrypted_secret).get("secret")
        except ValueError:
            secret = None
    if not secret:
        # Registrations created before signatures were required have no usable secret.
        raise HTTPException(
            status_code=401,
            detail="This webhook has no usable signing secret. Rotate its secret in NEXUS, then sign requests with the new one.",
        )
    return str(secret)


@router.post("/hooks/{path_token}")
async def receive_hook(path_token: str, request: Request, db: Session = Depends(get_db)):
    enforce_rate_limit(request, "webhook", 60, 60)
    body = await request.body()
    if len(body) > get_settings().max_payload_bytes:
        raise HTTPException(status_code=413, detail="Payload too large")
    hook = db.query(WebhookRegistration).filter(WebhookRegistration.path_token == path_token, WebhookRegistration.is_active.is_(True)).one_or_none()
    if hook is None:
        raise HTTPException(status_code=404, detail="Webhook not found")

    secret = _webhook_secret(hook)
    signature = request.headers.get("x-nexus-signature") or request.headers.get("x-hub-signature-256")
    if not signature:
        raise HTTPException(status_code=401, detail="Webhook signature required")
    if not verify_hmac(secret, body, signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    bind_system_workspace(db, hook.workspace_id)
    workflow = db.get(Workflow, hook.workflow_id)
    if workflow is None or workflow.workspace_id != hook.workspace_id or workflow.published_version_id is None:
        raise HTTPException(status_code=400, detail="Workflow is not published")
    try:
        payload = json.loads(body.decode() or "{}")
    except Exception:
        payload = {"raw": body.decode(errors="replace")}
    execution = WorkflowExecution(
        workspace_id=hook.workspace_id,
        workflow_id=workflow.id,
        workflow_version_id=workflow.published_version_id,
        trigger_type="webhook",
        status="queued",
        input=payload if isinstance(payload, dict) else {"value": payload},
    )
    db.add(execution)
    db.commit()
    queued = enqueue({"type": "workflow", "execution_id": str(execution.id)})
    if run_inline(queued):
        from app.engine.runtime import execute_workflow

        execute_workflow(db, execution.id)
        db.refresh(execution)
    return {"executionId": str(execution.id), "status": execution.status}


@router.post("/events/{path_token}")
async def receive_event(path_token: str, request: Request, db: Session = Depends(get_db)):
    enforce_rate_limit(request, "event", 60, 60)
    body = await request.body()
    if len(body) > get_settings().max_payload_bytes:
        raise HTTPException(status_code=413, detail="Payload too large")
    registration = (
        db.query(EventRegistration)
        .filter(EventRegistration.path_token == path_token, EventRegistration.is_active.is_(True))
        .one_or_none()
    )
    if registration is None:
        raise HTTPException(status_code=404, detail="Event trigger not found")
    try:
        payload = json.loads(body.decode() or "{}")
    except Exception:
        payload = {"raw": body.decode(errors="replace")}
    if not isinstance(payload, dict):
        payload = {"value": payload}
    idempotency_key = request.headers.get("idempotency-key") or (str(payload.get("id")) if payload.get("id") else None)
    bind_system_workspace(db, registration.workspace_id)
    record = accept_event(db, registration, payload, idempotency_key=idempotency_key)
    db.commit()
    if record.execution_id and record.status == "accepted" and not getattr(record, "duplicate", False):
        queued = enqueue({"type": "workflow", "execution_id": str(record.execution_id)})
        if run_inline(queued):
            from app.engine.runtime import execute_workflow

            execute_workflow(db, record.execution_id)
            db.refresh(record)
    return {
        "eventId": str(record.id),
        "executionId": str(record.execution_id) if record.execution_id else None,
        "status": record.status,
        "duplicate": bool(getattr(record, "duplicate", False)),
    }
