from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user, get_membership
from app.models import Agent, User, Workflow, WorkflowExecution, Workspace, WorkspaceMembership
from app.queue import redis_ok
from app.rls import current_context

router = APIRouter(tags=["workspaces"])


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    settings: dict | None = None


class MemberBody(BaseModel):
    email: str
    role: str = Field(pattern="^(admin|editor|viewer)$")


@router.get("/workspaces")
def list_workspaces(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    memberships = db.query(WorkspaceMembership).filter(WorkspaceMembership.user_id == user.id).all()
    result = []
    for membership in memberships:
        workspace = db.get(Workspace, membership.workspace_id)
        if workspace:
            result.append({"id": str(workspace.id), "name": workspace.name, "slug": workspace.slug, "role": membership.role, "settings": workspace.settings})
    return result


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    workspace = db.get(Workspace, workspace_id)
    return {"id": str(workspace.id), "name": workspace.name, "slug": workspace.slug, "settings": workspace.settings}


@router.patch("/workspaces/{workspace_id}")
def update_workspace(workspace_id: UUID, body: WorkspaceUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "admin")
    workspace = db.get(Workspace, workspace_id)
    if body.name:
        workspace.name = body.name
    if body.settings is not None:
        workspace.settings = body.settings
    db.commit()
    return {"id": str(workspace.id), "name": workspace.name, "settings": workspace.settings}


@router.get("/workspaces/{workspace_id}/overview")
def overview(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    workflows = db.query(Workflow).filter(Workflow.workspace_id == workspace_id, Workflow.status != "archived").order_by(Workflow.updated_at.desc()).all()
    agents = db.query(Agent).filter(Agent.workspace_id == workspace_id).all()
    executions = (
        db.query(WorkflowExecution)
        .filter(WorkflowExecution.workspace_id == workspace_id)
        .order_by(WorkflowExecution.created_at.desc())
        .limit(8)
        .all()
    )
    succeeded = db.query(WorkflowExecution).filter(WorkflowExecution.workspace_id == workspace_id, WorkflowExecution.status == "succeeded").count()
    failed = db.query(WorkflowExecution).filter(WorkflowExecution.workspace_id == workspace_id, WorkflowExecution.status == "failed").count()
    running = db.query(WorkflowExecution).filter(WorkflowExecution.workspace_id == workspace_id, WorkflowExecution.status.in_(["queued", "running", "waiting"])).count()
    return {
        "workflows": [{"id": str(item.id), "name": item.name, "status": item.status, "updatedAt": item.updated_at.isoformat()} for item in workflows[:6]],
        "agents": [{"id": str(item.id), "name": item.name, "status": item.status, "model": item.model} for item in agents if item.status == "active"][:6],
        "executions": [
            {
                "id": str(item.id),
                "workflowId": str(item.workflow_id),
                "status": item.status,
                "triggerType": item.trigger_type,
                "createdAt": item.created_at.isoformat(),
            }
            for item in executions
        ],
        "stats": {
            "workflowCount": len(workflows),
            "agentCount": len(agents),
            "succeeded": succeeded,
            "failed": failed,
            "running": running,
        },
        "system": {"api": "ok", "redis": redis_ok(), "database": "ok"},
    }


@router.get("/workspaces/{workspace_id}/members")
def members(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    rows = db.query(WorkspaceMembership).filter(WorkspaceMembership.workspace_id == workspace_id).all()
    result = []
    for row in rows:
        member = db.get(User, row.user_id)
        result.append({"id": str(row.id), "userId": str(row.user_id), "email": member.email if member else "", "displayName": member.display_name if member else "", "role": row.role})
    return result


@router.post("/workspaces/{workspace_id}/members")
def add_member(workspace_id: UUID, body: MemberBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "admin")
    email = body.email.strip().lower()
    if current_context(db) is not None:
        member_id = db.execute(text("SELECT nexus_private.find_user_by_email(:email)"), {"email": email}).scalar()
    else:
        member = db.query(User).filter(User.email == email, User.is_active.is_(True)).one_or_none()
        member_id = member.id if member else None
    if member_id is None:
        raise HTTPException(status_code=404, detail="User must register before joining a workspace")
    existing = (
        db.query(WorkspaceMembership)
        .filter(WorkspaceMembership.workspace_id == workspace_id, WorkspaceMembership.user_id == member_id)
        .one_or_none()
    )
    if existing:
        if existing.role == "owner":
            raise HTTPException(status_code=403, detail="The workspace owner role cannot be changed")
        existing.role = body.role
    else:
        db.add(WorkspaceMembership(workspace_id=workspace_id, user_id=member_id, role=body.role))
    db.commit()
    return {"ok": True}
