from __future__ import annotations

from collections import defaultdict
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents.providers import get_provider
from app.agents.runtime import run_agent
from app.db import utcnow
from app.engine.schema import WorkflowDefinition
from app.engine.validator import validate_workflow
from app.integrations.registry import get_connector
from app.models import (
    Agent,
    ApprovalRequest,
    Credential,
    ExecutionLog,
    ExecutionNodeRun,
    WorkflowExecution,
    WorkspaceKV,
)
from app.nodes.base import NodeContext, items_from_input
from app.nodes.registry import get_node_type
from app.security import decrypt_payload, redact


class ExecutionCancelled(RuntimeError):
    pass


class ExecutionWaiting(RuntimeError):
    def __init__(self, approval_id: str):
        super().__init__("waiting")
        self.approval_id = approval_id


def _log(db: Session, execution: WorkflowExecution, message: str, node_key: str | None = None, level: str = "info", data: dict | None = None) -> None:
    db.add(
        ExecutionLog(
            workspace_id=execution.workspace_id,
            execution_id=execution.id,
            node_key=node_key,
            level=level,
            message=message,
            data=redact(data) if data else None,
        )
    )


def _credential_payload(db: Session, workspace_id: UUID, credential_id: str | None) -> dict[str, Any] | None:
    if not credential_id:
        return None
    credential = db.get(Credential, UUID(str(credential_id)))
    if credential is None or credential.workspace_id != workspace_id:
        raise ValueError("Credential not found")
    if credential.status != "connected":
        raise ValueError("Credential is not connected")
    return decrypt_payload(credential.encrypted_payload)


def execute_workflow(db: Session, execution_id: UUID) -> WorkflowExecution:
    execution = db.get(WorkflowExecution, execution_id)
    if execution is None:
        raise ValueError("Execution not found")
    if execution.status in {"succeeded", "failed", "cancelled"}:
        return execution

    from app.models import WorkflowVersion

    version = db.get(WorkflowVersion, execution.workflow_version_id)
    if version is None or version.workspace_id != execution.workspace_id or version.workflow_id != execution.workflow_id:
        execution.status = "failed"
        execution.error = "Workflow version missing"
        execution.finished_at = utcnow()
        db.commit()
        return execution

    workflow = validate_workflow(version.definition)
    execution.status = "running"
    execution.started_at = execution.started_at or utcnow()
    _log(db, execution, "Execution started", data={"trigger": execution.trigger_type})
    db.commit()

    node_map = {node.id: node for node in workflow.nodes}
    incoming: dict[str, list] = defaultdict(list)
    outgoing: dict[str, list] = defaultdict(list)
    for connection in workflow.connections:
        incoming[connection.target].append(connection)
        outgoing[connection.source].append(connection)

    outputs: dict[str, dict[str, list[dict[str, Any]]]] = {}
    completed: set[str] = set()
    skipped: set[str] = set()
    loop_state: dict[str, Any] = {}
    trigger_payload = execution.input or {}

    existing_runs = {
        run.node_key: run
        for run in db.query(ExecutionNodeRun).filter(ExecutionNodeRun.execution_id == execution.id, ExecutionNodeRun.workspace_id == execution.workspace_id).all()
    }
    for run in existing_runs.values():
        if run.status == "succeeded" and run.output:
            outputs[run.node_key] = run.output.get("handles") or {"main": run.output.get("items") or []}
            completed.add(run.node_key)

    def ready_nodes() -> list[str]:
        ready = []
        for node in workflow.nodes:
            if node.id in completed or node.id in skipped:
                continue
            preds = incoming[node.id]
            if not preds:
                if node.type.startswith("trigger."):
                    ready.append(node.id)
                continue
            if all(pred.source in completed or pred.source in skipped for pred in preds):
                ready.append(node.id)
        ready.sort(key=lambda node_id: (node_map[node_id].position.y, node_map[node_id].position.x))
        return ready

    def gather_input(node_id: str) -> list[dict[str, Any]] | None:
        preds = incoming[node_id]
        if not preds:
            return items_from_input(trigger_payload)
        items: list[dict[str, Any]] = []
        active = False
        for pred in preds:
            if pred.source in skipped:
                continue
            handle_items = (outputs.get(pred.source) or {}).get(pred.sourceHandle)
            if handle_items is None and pred.sourceHandle == "main":
                handle_items = (outputs.get(pred.source) or {}).get("main", [])
            if handle_items:
                active = True
                items.extend(handle_items)
            elif handle_items == []:
                # Predecessor ran but produced no items on this handle.
                continue
        if not active and preds:
            return None
        return items

    try:
        safety = 0
        max_steps = max(50, len(workflow.nodes) * (workflow.settings.maxLoopIterations + 2))
        while True:
            db.refresh(execution)
            if execution.cancel_requested:
                raise ExecutionCancelled("Execution cancelled")
            safety += 1
            if safety > max_steps:
                raise RuntimeError("Execution exceeded the step limit")
            ready = ready_nodes()
            if not ready:
                break
            node_id = ready[0]
            node = node_map[node_id]
            spec = get_node_type(node.type)
            if spec is None:
                raise RuntimeError(f"Unknown node type {node.type}")
            input_items = gather_input(node_id)
            if input_items is None:
                skipped.add(node_id)
                run = existing_runs.get(node_id) or ExecutionNodeRun(
                    workspace_id=execution.workspace_id,
                    execution_id=execution.id,
                    node_key=node_id,
                    node_type=node.type,
                )
                run.status = "skipped"
                run.finished_at = utcnow()
                db.add(run)
                db.commit()
                continue

            run = existing_runs.get(node_id)
            if run is None:
                run = ExecutionNodeRun(
                    workspace_id=execution.workspace_id,
                    execution_id=execution.id,
                    node_key=node_id,
                    node_type=node.type,
                )
                db.add(run)
                existing_runs[node_id] = run
            run.status = "running"
            run.started_at = utcnow()
            run.input = {"items": redact(input_items)}
            db.commit()

            approval_decision = None
            if node.type == "util.approval":
                pending = (
                    db.query(ApprovalRequest)
                    .filter(
                        ApprovalRequest.execution_id == execution.id,
                        ApprovalRequest.workspace_id == execution.workspace_id,
                        ApprovalRequest.node_key == node_id,
                    )
                    .order_by(ApprovalRequest.created_at.desc())
                    .first()
                )
                if pending is None:
                    approval = ApprovalRequest(
                        workspace_id=execution.workspace_id,
                        execution_id=execution.id,
                        node_key=node_id,
                        action="workflow.approval",
                        payload=redact({"message": node.parameters.get("message"), "items": input_items}),
                        status="pending",
                    )
                    db.add(approval)
                    run.status = "waiting"
                    execution.status = "waiting"
                    _log(db, execution, "Waiting for approval", node_id)
                    db.commit()
                    return execution
                if pending.status == "pending":
                    execution.status = "waiting"
                    run.status = "waiting"
                    db.commit()
                    return execution
                approval_decision = pending.status

            attempts = max(1, int(node.retry) + 1)
            last_error = None
            result = None
            for attempt in range(1, attempts + 1):
                run.attempt = attempt
                try:
                    credential = _credential_payload(db, execution.workspace_id, node.credentialId)

                    def kv_get(key: str):
                        row = (
                            db.query(WorkspaceKV)
                            .filter(WorkspaceKV.workspace_id == execution.workspace_id, WorkspaceKV.key == key)
                            .one_or_none()
                        )
                        return row.value if row else None

                    def kv_set(key: str, value: dict):
                        row = (
                            db.query(WorkspaceKV)
                            .filter(WorkspaceKV.workspace_id == execution.workspace_id, WorkspaceKV.key == key)
                            .one_or_none()
                        )
                        if row is None:
                            row = WorkspaceKV(workspace_id=execution.workspace_id, key=key, value=value)
                            db.add(row)
                        else:
                            row.value = value
                        db.flush()

                    def invoke_integration(integration: str, action: str, creds: dict, params: dict):
                        connector = get_connector(integration)
                        if connector is None:
                            raise ValueError(f"Unknown integration {integration}")
                        return connector.execute(action, creds, params)

                    def run_agent_tool(agent_id: str, message: str):
                        agent = db.get(Agent, UUID(agent_id))
                        if agent is None or agent.workspace_id != execution.workspace_id:
                            raise ValueError("Agent not found")
                        agent_execution = run_agent(db, agent=agent, message=message)
                        if agent_execution.status != "succeeded":
                            raise ValueError(agent_execution.error or "Agent failed")
                        return agent_execution.output or {}

                    provider_name = "local" if (execution.input or {}).get("useLocalProvider") else "grok"
                    if (node.parameters or {}).get("model") == "local":
                        provider_name = "local"

                    ctx = NodeContext(
                        workspace_id=str(execution.workspace_id),
                        execution_id=str(execution.id),
                        node_id=node_id,
                        parameters=node.parameters,
                        credential=credential,
                        input_items=input_items,
                        settings=workflow.settings.model_dump(),
                        services={
                            "trigger_payload": trigger_payload,
                            "kv_get": kv_get,
                            "kv_set": kv_set,
                            "invoke_integration": invoke_integration,
                            "run_agent": run_agent_tool,
                            "model_provider": get_provider(provider_name),
                            "approval_decision": approval_decision,
                            "loop_state": loop_state,
                        },
                    )
                    result = spec.execute(ctx)
                    last_error = None
                    break
                except Exception as exc:
                    last_error = str(exc)
                    _log(db, execution, f"Node attempt {attempt} failed: {last_error}", node_id, "error")
                    db.commit()
            if last_error or result is None:
                run.status = "failed"
                run.error = last_error
                run.finished_at = utcnow()
                execution.status = "failed"
                execution.error = f"{node.name}: {last_error}"
                execution.finished_at = utcnow()
                _log(db, execution, execution.error, node_id, "error")
                db.commit()
                return execution

            handles = result.handles or {"main": result.items}
            outputs[node_id] = handles
            run.status = "succeeded"
            run.output = {"items": redact(result.items), "handles": redact(handles)}
            run.finished_at = utcnow()
            run.error = None
            for message in result.logs:
                _log(db, execution, message, node_id)
            _log(db, execution, f"Node {node.name} succeeded", node_id)

            if node.type == "logic.loop":
                state = loop_state.get(node_id) or {}
                if handles.get("loop"):
                    completed.discard(node_id)
                    # Allow the loop body to run again.
                    for connection in outgoing[node_id]:
                        if connection.sourceHandle == "loop":
                            _reset_downstream(connection.target, outgoing, completed, skipped, outputs)
                    db.commit()
                    continue
            completed.add(node_id)
            db.commit()

        final_items = []
        for node in workflow.nodes:
            if node.id in outputs and node.id in completed:
                final_items = outputs[node.id].get("main") or outputs[node.id].get("done") or final_items
        execution.status = "succeeded"
        execution.output = {"items": redact(final_items)}
        execution.finished_at = utcnow()
        _log(db, execution, "Execution succeeded")
        db.commit()
        return execution
    except ExecutionCancelled:
        execution.status = "cancelled"
        execution.finished_at = utcnow()
        _log(db, execution, "Execution cancelled", level="warning")
        db.commit()
        return execution
    except Exception as exc:
        execution.status = "failed"
        execution.error = str(exc)
        execution.finished_at = utcnow()
        _log(db, execution, str(exc), level="error")
        db.commit()
        return execution


def _reset_downstream(start: str, outgoing: dict, completed: set, skipped: set, outputs: dict) -> None:
    stack = [start]
    seen = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        completed.discard(current)
        skipped.discard(current)
        outputs.pop(current, None)
        for connection in outgoing.get(current, []):
            stack.append(connection.target)
