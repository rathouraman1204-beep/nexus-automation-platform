from __future__ import annotations

import time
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


class ExecutionTimedOut(RuntimeError):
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

    # Nodes reached from each loop's "loop" output. Edges from them back to the loop close the cycle.
    loop_bodies = {node.id: _loop_body(node.id, outgoing) for node in workflow.nodes if node.type == "logic.loop"}

    def is_back_edge(connection) -> bool:
        return connection.source in loop_bodies.get(connection.target, ())

    def is_active_loop(node_id: str) -> bool:
        return bool((loop_state.get(node_id) or {}).get("active"))

    existing_runs = {
        run.node_key: run
        for run in db.query(ExecutionNodeRun).filter(ExecutionNodeRun.execution_id == execution.id, ExecutionNodeRun.workspace_id == execution.workspace_id).all()
    }
    for run in sorted(existing_runs.values(), key=lambda item: item.started_at or item.finished_at or utcnow()):
        if run.status in {"succeeded", "running"} and (run.output or {}).get("loop"):
            loop_state[run.node_key] = dict(run.output["loop"])
        if run.status == "succeeded" and run.output:
            outputs[run.node_key] = run.output.get("handles") or {"main": run.output.get("items") or []}
            completed.add(run.node_key)

    def ready_nodes() -> list[str]:
        ready = []
        for node in workflow.nodes:
            if node.id in completed or node.id in skipped:
                continue
            preds = [pred for pred in incoming[node.id] if not is_back_edge(pred)]
            if any(is_active_loop(pred.source) and pred.sourceHandle != "loop" for pred in preds):
                continue
            if not preds:
                if node.type.startswith("trigger."):
                    ready.append(node.id)
                continue
            if all(pred.source in completed or pred.source in skipped for pred in preds):
                ready.append(node.id)
        ready.sort(key=lambda node_id: (node_map[node_id].position.y, node_map[node_id].position.x))
        return ready

    def gather_input(node_id: str) -> list[dict[str, Any]] | None:
        preds = [pred for pred in incoming[node_id] if not is_back_edge(pred)]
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

    def advance_loop() -> bool:
        """After a loop body finishes, let the most recently started loop run again."""
        loop_id = next((node_id for node_id in reversed(loop_state) if is_active_loop(node_id)), None)
        if loop_id is None:
            return False
        state = loop_state[loop_id]
        for connection in incoming[loop_id]:
            if is_back_edge(connection) and connection.source in completed:
                state["results"].extend((outputs.get(connection.source) or {}).get(connection.sourceHandle) or [])
        if state["index"] < len(state["items"]):
            for node_id in loop_bodies[loop_id]:
                completed.discard(node_id)
                skipped.discard(node_id)
                outputs.pop(node_id, None)
                loop_state.pop(node_id, None)
                if node_id in existing_runs:
                    existing_runs[node_id].status = "pending"
        completed.discard(loop_id)
        return True

    time_limit = max(1, workflow.settings.timeoutSeconds)
    deadline = time.monotonic() + time_limit

    def check_interrupt() -> None:
        """Raise when the user cancelled the run or its time limit passed."""
        cancelled = db.query(WorkflowExecution.cancel_requested).filter(WorkflowExecution.id == execution.id).scalar()
        if cancelled:
            raise ExecutionCancelled("Execution cancelled")
        if time.monotonic() >= deadline:
            raise ExecutionTimedOut(f"Execution timed out after {time_limit} seconds")

    run = None
    try:
        safety = 0
        iterations = max(
            [workflow.settings.maxLoopIterations]
            + [int(node_map[node_id].parameters.get("maxIterations") or 0) for node_id in loop_bodies]
        )
        max_steps = max(50, len(workflow.nodes) * (iterations + 2) ** max(1, _loop_depth(loop_bodies)))
        while True:
            check_interrupt()
            safety += 1
            if safety > max_steps:
                raise RuntimeError("Execution exceeded the step limit")
            ready = ready_nodes()
            if not ready:
                if advance_loop():
                    continue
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
                existing_runs[node_id] = run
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
            repeated = run.status == "pending"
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
                # Each pass of a loop needs its own decision.
                if pending is None or repeated:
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
                            "check_interrupt": check_interrupt,
                        },
                    )
                    result = spec.execute(ctx)
                    last_error = None
                    break
                except (ExecutionCancelled, ExecutionTimedOut):
                    raise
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
            if node_id in loop_state:
                run.output["loop"] = redact(loop_state[node_id])
            run.finished_at = utcnow()
            run.error = None
            for message in result.logs:
                _log(db, execution, message, node_id)
            _log(db, execution, f"Node {node.name} succeeded", node_id)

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
        if run is not None and run.status == "running":
            run.status = "cancelled"
            run.finished_at = utcnow()
        execution.status = "cancelled"
        execution.finished_at = utcnow()
        _log(db, execution, "Execution cancelled", level="warning")
        db.commit()
        return execution
    except Exception as exc:
        if run is not None and run.status == "running":
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
        execution.status = "failed"
        execution.error = str(exc)
        execution.finished_at = utcnow()
        _log(db, execution, str(exc), level="error")
        db.commit()
        return execution


def _loop_body(loop_id: str, outgoing: dict) -> set[str]:
    """Nodes that run once per loop pass."""
    stack = [connection.target for connection in outgoing[loop_id] if connection.sourceHandle == "loop"]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current == loop_id or current in seen:
            continue
        seen.add(current)
        stack.extend(connection.target for connection in outgoing[current])
    return seen


def _loop_depth(loop_bodies: dict[str, set[str]]) -> int:
    """How many loops are nested around the deepest node."""
    members = set().union(*loop_bodies.values()) if loop_bodies else set()
    return max((sum(node_id in body for body in loop_bodies.values()) for node_id in members), default=0)
