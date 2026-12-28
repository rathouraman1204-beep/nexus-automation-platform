import secrets
from uuid import UUID

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import get_current_user, get_membership
from app.engine.validator import WorkflowValidationError, validate_workflow
from app.models import EventRegistration, PollJob, ScheduledJob, User, WebhookRegistration, Workflow, WorkflowExecution, WorkflowVersion
from app.queue import enqueue, run_inline
from app.security import encrypt_payload, hash_secret
from app.services.audit import write_audit
from app.services.triggers import next_schedule_time
from app.services.workflow_builder import generate_workflow
from app.services.workflows import create_workflow, save_draft

router = APIRouter(tags=["workflows"])


class WorkflowCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    definition: dict | None = None


class WorkflowSave(BaseModel):
    definition: dict


class GenerateBody(BaseModel):
    prompt: str = Field(min_length=8)
    provider: str = "local"


class RunBody(BaseModel):
    input: dict = {}
    test: bool = False


def _version(db: Session, workflow: Workflow, version_id: UUID | None) -> WorkflowVersion | None:
    version = db.get(WorkflowVersion, version_id) if version_id else None
    if version is None or version.workspace_id != workflow.workspace_id or version.workflow_id != workflow.id:
        return None
    return version


def serialize_workflow(db: Session, workflow: Workflow) -> dict:
    draft = _version(db, workflow, workflow.draft_version_id)
    published = _version(db, workflow, workflow.published_version_id)
    return {
        "id": str(workflow.id),
        "name": workflow.name,
        "description": workflow.description,
        "status": workflow.status,
        "draftVersionId": str(workflow.draft_version_id) if workflow.draft_version_id else None,
        "publishedVersionId": str(workflow.published_version_id) if workflow.published_version_id else None,
        "definition": draft.definition if draft else None,
        "publishedDefinition": published.definition if published else None,
        "updatedAt": workflow.updated_at.isoformat(),
        "createdAt": workflow.created_at.isoformat(),
    }


def _dispatch(db: Session, execution: WorkflowExecution) -> None:
    queued = enqueue({"type": "workflow", "execution_id": str(execution.id)})
    if run_inline(queued):
        from app.engine.runtime import execute_workflow

        execute_workflow(db, execution.id)


@router.get("/workspaces/{workspace_id}/workflows")
def list_workflows(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    rows = db.query(Workflow).filter(Workflow.workspace_id == workspace_id, Workflow.status != "archived").order_by(Workflow.updated_at.desc()).all()
    return [serialize_workflow(db, row) for row in rows]


@router.post("/workspaces/{workspace_id}/workflows")
def create(workspace_id: UUID, body: WorkflowCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    try:
        workflow = create_workflow(db, workspace_id=workspace_id, user_id=user.id, name=body.name, description=body.description, definition=body.definition)
    except (WorkflowValidationError, Exception) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    return serialize_workflow(db, workflow)


@router.get("/workspaces/{workspace_id}/workflows/{workflow_id}")
def get_workflow(workspace_id: UUID, workflow_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return serialize_workflow(db, workflow)


@router.put("/workspaces/{workspace_id}/workflows/{workflow_id}")
def save(workspace_id: UUID, workflow_id: UUID, body: WorkflowSave, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    try:
        save_draft(db, workflow, user.id, body.definition)
    except (WorkflowValidationError, Exception) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    return serialize_workflow(db, workflow)


@router.post("/workspaces/{workspace_id}/workflows/{workflow_id}/publish")
def publish(workspace_id: UUID, workflow_id: UUID, response: Response, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    draft = _version(db, workflow, workflow.draft_version_id)
    if draft is None:
        raise HTTPException(status_code=400, detail="No draft to publish")
    validate_workflow(draft.definition)
    workflow.published_version_id = draft.id
    workflow.status = "published"
    secret = _sync_triggers(db, workflow, draft.definition)
    write_audit(db, action="workflow.publish", resource_type="workflow", resource_id=str(workflow.id), workspace_id=workspace_id, actor_user_id=user.id)
    db.commit()
    payload = serialize_workflow(db, workflow)
    if secret:
        payload.update(_secret_once(response, secret))
    return payload


def _secret_once(response: Response, secret: str) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {
        "webhookSecret": secret,
        "webhookSecretNotice": "Store this secret now. NEXUS keeps a keyed hash and an encrypted copy used only to verify HMAC signatures.",
    }


def _issue_webhook_secret(hook: WebhookRegistration) -> str:
    secret = secrets.token_urlsafe(24)
    hook.secret_hash = hash_secret(secret)
    hook.encrypted_secret = encrypt_payload({"secret": secret})
    hook.secret_hint = secret[-4:]
    return secret


def _sync_triggers(db: Session, workflow: Workflow, definition: dict) -> str | None:
    """Match stored triggers to the definition. Returns a webhook secret only when one was just issued."""
    issued = None
    nodes = definition.get("nodes") or []
    has_webhook = any(node.get("type") == "trigger.webhook" for node in nodes)
    has_event = any(node.get("type") == "trigger.event" for node in nodes)
    schedule_nodes = [node for node in nodes if node.get("type") == "trigger.schedule"]
    poll_nodes = [node for node in nodes if node.get("type") == "trigger.poll"]
    existing_hook = db.query(WebhookRegistration).filter(WebhookRegistration.workflow_id == workflow.id, WebhookRegistration.workspace_id == workflow.workspace_id).one_or_none()
    if has_webhook:
        if existing_hook is None:
            existing_hook = WebhookRegistration(
                workspace_id=workflow.workspace_id,
                workflow_id=workflow.id,
                path_token=secrets.token_urlsafe(18),
            )
            db.add(existing_hook)
        existing_hook.is_active = True
        # Registrations created before signatures were required have no encrypted secret.
        if not existing_hook.encrypted_secret:
            issued = _issue_webhook_secret(existing_hook)
        db.flush()
    elif existing_hook:
        existing_hook.is_active = False

    db.query(ScheduledJob).filter(ScheduledJob.workflow_id == workflow.id, ScheduledJob.workspace_id == workflow.workspace_id).delete()
    for node in schedule_nodes:
        cron = (node.get("parameters") or {}).get("cron") or "0 * * * *"
        if not croniter.is_valid(cron):
            raise HTTPException(status_code=400, detail="Invalid cron expression")
        timezone = (definition.get("settings") or {}).get("timezone") or "UTC"
        try:
            nxt = next_schedule_time(cron, timezone, utcnow())
        except (OSError, ValueError, KeyError):
            raise HTTPException(status_code=400, detail="Invalid schedule timezone")
        db.add(
            ScheduledJob(
                workspace_id=workflow.workspace_id,
                workflow_id=workflow.id,
                cron=cron,
                timezone=timezone,
                next_run_at=nxt,
                is_active=True,
            )
        )

    db.query(PollJob).filter(PollJob.workflow_id == workflow.id, PollJob.workspace_id == workflow.workspace_id).delete()
    for node in poll_nodes:
        params = node.get("parameters") or {}
        url = params.get("url")
        if not url:
            raise HTTPException(status_code=400, detail="Polling trigger requires a url")
        from app.security import SSRFError, assert_safe_url

        try:
            from app.config import get_settings

            assert_safe_url(str(url), allow_mock=get_settings().nexus_allow_mock_integrations)
        except SSRFError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        db.add(
            PollJob(
                workspace_id=workflow.workspace_id,
                workflow_id=workflow.id,
                node_key=node.get("id") or "poll",
                url=str(url),
                interval_seconds=int(params.get("intervalSeconds") or 60),
                items_path=str(params.get("itemsPath") or "items"),
                id_field=str(params.get("idField") or "id"),
                cursor={"seen": []},
                next_poll_at=utcnow(),
                is_active=True,
            )
        )

    existing_event = db.query(EventRegistration).filter(EventRegistration.workflow_id == workflow.id, EventRegistration.workspace_id == workflow.workspace_id).one_or_none()
    if has_event and existing_event is None:
        db.add(
            EventRegistration(
                workspace_id=workflow.workspace_id,
                workflow_id=workflow.id,
                path_token=secrets.token_urlsafe(18),
                is_active=True,
            )
        )
    elif has_event and existing_event:
        existing_event.is_active = True
    elif existing_event:
        existing_event.is_active = False
    return issued


@router.get("/workspaces/{workspace_id}/workflows/{workflow_id}/triggers")
def trigger_info(workspace_id: UUID, workflow_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.config import get_settings

    public = get_settings().nexus_public_url.rstrip("/")
    hook = db.query(WebhookRegistration).filter(WebhookRegistration.workflow_id == workflow_id, WebhookRegistration.workspace_id == workspace_id).one_or_none()
    event = db.query(EventRegistration).filter(EventRegistration.workflow_id == workflow_id, EventRegistration.workspace_id == workspace_id).one_or_none()
    polls = db.query(PollJob).filter(PollJob.workflow_id == workflow_id, PollJob.workspace_id == workspace_id).all()
    return {
        "webhook": None if hook is None else {
            "url": f"{public}/hooks/{hook.path_token}",
            "active": hook.is_active,
            "hasSecret": bool(hook.encrypted_secret),
            "secretHint": hook.secret_hint,
        },
        "event": None if event is None else {"url": f"{public}/events/{event.path_token}", "active": event.is_active},
        "polls": [
            {
                "url": job.url,
                "intervalSeconds": job.interval_seconds,
                "nextPollAt": job.next_poll_at.isoformat(),
                "lastPollAt": job.last_poll_at.isoformat() if job.last_poll_at else None,
                "cursorSize": len((job.cursor or {}).get("seen") or []),
                "lastError": job.last_error,
                "active": job.is_active,
            }
            for job in polls
        ],
    }


@router.post("/workspaces/{workspace_id}/workflows/{workflow_id}/poll")
def poll_now(workspace_id: UUID, workflow_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    jobs = db.query(PollJob).filter(PollJob.workflow_id == workflow_id, PollJob.workspace_id == workspace_id, PollJob.is_active.is_(True)).all()
    if not jobs:
        raise HTTPException(status_code=404, detail="No active polling trigger")
    from app.services.triggers import poll_once

    from app.services.triggers import dispatch_executions

    results = []
    pending: list[str] = []
    for job in jobs:
        try:
            result = poll_once(db, job)
            pending.extend(result.get("executions") or [])
            results.append(result)
        except Exception as exc:
            job.last_error = str(exc)
            results.append({"error": str(exc)})
    db.commit()
    dispatch_executions(db, pending)
    return {"results": results}


@router.post("/workspaces/{workspace_id}/workflows/{workflow_id}/run")
def run(workspace_id: UUID, workflow_id: UUID, body: RunBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    version_id = workflow.draft_version_id if body.test or workflow.published_version_id is None else workflow.published_version_id
    if _version(db, workflow, version_id) is None:
        raise HTTPException(status_code=400, detail="Workflow has no version")
    execution = WorkflowExecution(
        workspace_id=workspace_id,
        workflow_id=workflow.id,
        workflow_version_id=version_id,
        trigger_type="test" if body.test else "manual",
        status="queued",
        input=body.input or {},
    )
    db.add(execution)
    db.commit()
    _dispatch(db, execution)
    db.refresh(execution)
    return {"id": str(execution.id), "status": execution.status, "output": execution.output, "error": execution.error}


@router.get("/workspaces/{workspace_id}/workflows/{workflow_id}/export")
def export_workflow(workspace_id: UUID, workflow_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    draft = _version(db, workflow, workflow.draft_version_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Workflow version not found")
    return draft.definition


@router.post("/workspaces/{workspace_id}/workflows/import")
def import_workflow(workspace_id: UUID, body: WorkflowSave, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    definition = body.definition
    try:
        validate_workflow(definition)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    workflow = create_workflow(
        db,
        workspace_id=workspace_id,
        user_id=user.id,
        name=definition.get("name") or "Imported workflow",
        definition=definition,
    )
    db.commit()
    return serialize_workflow(db, workflow)


@router.post("/workspaces/{workspace_id}/workflows/generate")
def generate(workspace_id: UUID, body: GenerateBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    result = generate_workflow(body.prompt, body.provider)
    workflow = create_workflow(
        db,
        workspace_id=workspace_id,
        user_id=user.id,
        name=result["definition"].get("name") or "Generated workflow",
        description=body.prompt,
        definition=result["definition"],
    )
    db.commit()
    result["workflow"] = serialize_workflow(db, workflow)
    result["activated"] = False
    return result


@router.get("/workspaces/{workspace_id}/workflows/{workflow_id}/webhook")
def webhook_info(workspace_id: UUID, workflow_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    hook = db.query(WebhookRegistration).filter(WebhookRegistration.workflow_id == workflow_id, WebhookRegistration.workspace_id == workspace_id).one_or_none()
    if hook is None:
        return {"registered": False}
    from app.config import get_settings

    return {
        "registered": True,
        "url": f"{get_settings().nexus_public_url.rstrip('/')}/hooks/{hook.path_token}",
        "secretHint": hook.secret_hint,
        "active": hook.is_active,
    }


@router.post("/workspaces/{workspace_id}/workflows/{workflow_id}/webhook/rotate-secret")
def rotate_webhook_secret(workspace_id: UUID, workflow_id: UUID, response: Response, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Replace the signing secret. The previous secret stops working immediately."""
    get_membership(workspace_id, user, db, "editor")
    hook = (
        db.query(WebhookRegistration)
        .filter(WebhookRegistration.workflow_id == workflow_id, WebhookRegistration.workspace_id == workspace_id, WebhookRegistration.is_active.is_(True))
        .with_for_update()
        .one_or_none()
    )
    if hook is None:
        raise HTTPException(status_code=404, detail="This workflow has no published webhook trigger")
    secret = _issue_webhook_secret(hook)
    write_audit(db, action="webhook.rotate_secret", resource_type="workflow", resource_id=str(workflow_id), workspace_id=workspace_id, actor_user_id=user.id)
    db.commit()
    return _secret_once(response, secret)


@router.delete("/workspaces/{workspace_id}/workflows/{workflow_id}")
def archive(workspace_id: UUID, workflow_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    workflow = db.get(Workflow, workflow_id)
    if workflow is None or workflow.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    workflow.status = "archived"
    # An archived workflow must stop accepting webhooks, events, schedules, and polls.
    _sync_triggers(db, workflow, {"nodes": []})
    db.commit()
    return {"ok": True}
