from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user, get_membership
from app.models import ApprovalRequest, ExecutionLog, ExecutionNodeRun, User, Workflow, WorkflowExecution
from app.queue import enqueue

router = APIRouter(tags=["executions"])


def serialize_execution(item: WorkflowExecution) -> dict:
    duration = None
    if item.started_at and item.finished_at:
        duration = (item.finished_at - item.started_at).total_seconds()
    return {
        "id": str(item.id),
        "workflowId": str(item.workflow_id),
        "status": item.status,
        "triggerType": item.trigger_type,
        "input": item.input,
        "output": item.output,
        "error": item.error,
        "startedAt": item.started_at.isoformat() if item.started_at else None,
        "finishedAt": item.finished_at.isoformat() if item.finished_at else None,
        "createdAt": item.created_at.isoformat(),
        "durationSeconds": duration,
    }


@router.get("/workspaces/{workspace_id}/executions")
def list_executions(
    workspace_id: UUID,
    status: str | None = None,
    q: str | None = None,
    workflow_id: UUID | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_membership(workspace_id, user, db)
    query = db.query(WorkflowExecution).filter(WorkflowExecution.workspace_id == workspace_id)
    if status:
        query = query.filter(WorkflowExecution.status == status)
    if workflow_id:
        query = query.filter(WorkflowExecution.workflow_id == workflow_id)
    rows = query.order_by(WorkflowExecution.created_at.desc()).limit(200).all()
    result = []
    for row in rows:
        payload = serialize_execution(row)
        workflow = db.get(Workflow, row.workflow_id)
        payload["workflowName"] = workflow.name if workflow and workflow.workspace_id == workspace_id else ""
        if q and q.lower() not in (payload["workflowName"] + payload["status"] + payload["id"]).lower():
            continue
        result.append(payload)
    return result


@router.get("/workspaces/{workspace_id}/executions/{execution_id}")
def get_execution(workspace_id: UUID, execution_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    execution = db.get(WorkflowExecution, execution_id)
    if execution is None or execution.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Execution not found")
    nodes = db.query(ExecutionNodeRun).filter(ExecutionNodeRun.execution_id == execution.id, ExecutionNodeRun.workspace_id == workspace_id).all()
    logs = db.query(ExecutionLog).filter(ExecutionLog.execution_id == execution.id, ExecutionLog.workspace_id == workspace_id).order_by(ExecutionLog.created_at.asc()).all()
    payload = serialize_execution(execution)
    payload["nodes"] = [
        {
            "id": str(node.id),
            "nodeKey": node.node_key,
            "nodeType": node.node_type,
            "status": node.status,
            "attempt": node.attempt,
            "input": node.input,
            "output": node.output,
            "error": node.error,
            "startedAt": node.started_at.isoformat() if node.started_at else None,
            "finishedAt": node.finished_at.isoformat() if node.finished_at else None,
        }
        for node in nodes
    ]
    payload["logs"] = [
        {"id": str(log.id), "nodeKey": log.node_key, "level": log.level, "message": log.message, "data": log.data, "createdAt": log.created_at.isoformat()}
        for log in logs
    ]
    return payload


@router.post("/workspaces/{workspace_id}/executions/{execution_id}/cancel")
def cancel(workspace_id: UUID, execution_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    execution = db.get(WorkflowExecution, execution_id)
    if execution is None or execution.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Execution not found")
    execution.cancel_requested = True
    if execution.status in {"queued", "waiting"}:
        execution.status = "cancelled"
    db.commit()
    return serialize_execution(execution)


@router.post("/workspaces/{workspace_id}/executions/{execution_id}/retry")
def retry(workspace_id: UUID, execution_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    execution = db.get(WorkflowExecution, execution_id)
    if execution is None or execution.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Execution not found")
    clone = WorkflowExecution(
        workspace_id=workspace_id,
        workflow_id=execution.workflow_id,
        workflow_version_id=execution.workflow_version_id,
        trigger_type="retry",
        status="queued",
        input=execution.input,
    )
    db.add(clone)
    db.commit()
    queued = enqueue({"type": "workflow", "execution_id": str(clone.id)})
    from app.config import get_settings

    if get_settings().nexus_inline_worker or not queued:
        from app.engine.runtime import execute_workflow

        execute_workflow(db, clone.id)
        db.refresh(clone)
    return serialize_execution(clone)


@router.get("/workspaces/{workspace_id}/approvals")
def approvals(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    rows = (
        db.query(ApprovalRequest)
        .filter(ApprovalRequest.workspace_id == workspace_id)
        .order_by(ApprovalRequest.created_at.desc())
        .limit(100)
        .all()
    )
    return [
        {
            "id": str(row.id),
            "executionId": str(row.execution_id) if row.execution_id else None,
            "action": row.action,
            "payload": row.payload,
            "status": row.status,
            "createdAt": row.created_at.isoformat(),
        }
        for row in rows
    ]


@router.post("/workspaces/{workspace_id}/approvals/{approval_id}/{decision}")
def decide(workspace_id: UUID, approval_id: UUID, decision: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="Decision must be approved or rejected")
    approval = db.get(ApprovalRequest, approval_id)
    if approval is None or approval.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Approval not found")
    if approval.status != "pending":
        raise HTTPException(status_code=400, detail="Approval already decided")
    from app.db import utcnow

    approval.status = decision
    approval.decided_by = user.id
    approval.decided_at = utcnow()
    db.commit()
    if approval.execution_id:
        execution = db.get(WorkflowExecution, approval.execution_id)
        if execution and execution.workspace_id == workspace_id and execution.status == "waiting":
            execution.status = "queued"
            db.commit()
            queued = enqueue({"type": "workflow", "execution_id": str(execution.id)})
            from app.config import get_settings

            if get_settings().nexus_inline_worker or not queued:
                from app.engine.runtime import execute_workflow

                execute_workflow(db, execution.id)
    return {"id": str(approval.id), "status": approval.status}
