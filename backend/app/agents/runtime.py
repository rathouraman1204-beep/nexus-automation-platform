from __future__ import annotations

import json
from typing import Any, Callable
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents.providers import ProviderError, get_provider
from app.agents.tools import BUILTIN_TOOLS, tool_schemas
from app.db import utcnow
from app.models import Agent, AgentConversation, AgentExecution, AgentMemory, AgentMessage, AgentTeam, AgentTool, ApprovalRequest
from app.nodes.base import NodeContext
from app.security import redact


class AgentRuntimeError(RuntimeError):
    pass


def _provider_for_agent(agent: Agent, credential: dict[str, Any] | None = None):
    api_key = None
    base_url = None
    if credential:
        api_key = credential.get("api_key") or credential.get("token")
        base_url = credential.get("base_url")
    return get_provider(agent.provider, api_key=api_key, base_url=base_url)


def run_agent(
    db: Session,
    *,
    agent: Agent,
    message: str,
    conversation_id: UUID | None = None,
    execution: AgentExecution | None = None,
    credential: dict[str, Any] | None = None,
    tool_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> AgentExecution:
    if agent.status != "active":
        raise AgentRuntimeError("Agent is not active")
    if conversation_id is not None:
        conversation = db.get(AgentConversation, conversation_id)
        if conversation is None or conversation.workspace_id != agent.workspace_id or conversation.agent_id != agent.id:
            raise AgentRuntimeError("Conversation not found")
    execution = execution or AgentExecution(
        workspace_id=agent.workspace_id,
        agent_id=agent.id,
        conversation_id=conversation_id,
        status="running",
        input={"message": message},
        started_at=utcnow(),
    )
    if execution.id is None:
        db.add(execution)
        db.flush()
    execution.status = "running"
    execution.started_at = execution.started_at or utcnow()

    tools = db.query(AgentTool).filter(AgentTool.agent_id == agent.id, AgentTool.workspace_id == agent.workspace_id).all()
    tool_keys = [tool.tool_key for tool in tools] or list((agent.permissions or {}).get("tools") or [])
    memories = (
        db.query(AgentMemory)
        .filter(AgentMemory.agent_id == agent.id, AgentMemory.workspace_id == agent.workspace_id)
        .order_by(AgentMemory.created_at.desc())
        .limit(8)
        .all()
    )
    history: list[dict[str, str]] = [{"role": "system", "content": agent.instructions or "You are a NEXUS agent."}]
    if memories and (agent.memory_config or {}).get("enabled", True):
        history.append({"role": "system", "content": "Memory:\n" + "\n".join(item.content for item in memories)})
    if conversation_id:
        prior = (
            db.query(AgentMessage)
            .filter(AgentMessage.conversation_id == conversation_id, AgentMessage.workspace_id == agent.workspace_id)
            .order_by(AgentMessage.created_at.asc())
            .all()
        )
        for item in prior[-12:]:
            history.append({"role": item.role, "content": item.content})
    history.append({"role": "user", "content": message})

    provider = _provider_for_agent(agent, credential)
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    max_iterations = max(1, agent.max_iterations)
    final_text = ""

    try:
        for iteration in range(1, max_iterations + 1):
            db.refresh(execution)
            if execution.cancel_requested:
                execution.status = "cancelled"
                execution.finished_at = utcnow()
                db.commit()
                return execution
            execution.iteration_count = iteration
            completion = provider.complete(
                model=agent.model,
                messages=history,
                tools=tool_schemas(tool_keys) or None,
                temperature=float((agent.model_config_json or {}).get("temperature", 0.2)),
                max_tokens=int((agent.model_config_json or {}).get("maxTokens", 800)),
            )
            for key in usage:
                usage[key] += int((completion.get("usage") or {}).get(key, 0))
            tool_calls = completion.get("tool_calls") or []
            if not tool_calls:
                final_text = completion.get("text") or ""
                break
            history.append({"role": "assistant", "content": completion.get("text") or "", "tool_calls": tool_calls})
            for call in tool_calls:
                function = call.get("function") or {}
                name = function.get("name")
                if name not in tool_keys:
                    raise AgentRuntimeError(f"Tool {name} is not permitted")
                args = function.get("arguments") or "{}"
                parsed = json.loads(args) if isinstance(args, str) else args
                spec = BUILTIN_TOOLS.get(name, {})
                needs_approval = bool(spec.get("sensitive")) or bool((agent.permissions or {}).get("requireApproval"))
                assigned = next((tool for tool in tools if tool.tool_key == name), None)
                if assigned and assigned.requires_approval:
                    needs_approval = True
                if needs_approval:
                    approval = ApprovalRequest(
                        workspace_id=agent.workspace_id,
                        agent_execution_id=execution.id,
                        action=name,
                        payload=redact(parsed),
                        status="pending",
                    )
                    db.add(approval)
                    execution.status = "waiting"
                    execution.output = {"pendingApproval": str(approval.id), "tool": name}
                    execution.token_usage = usage
                    db.commit()
                    return execution
                result = (tool_executor or (lambda n, a: _default_tool(db, agent, n, a)))(name, parsed)
                history.append({"role": "tool", "tool_call_id": call.get("id"), "content": json.dumps(redact(result))})
        else:
            raise AgentRuntimeError("Agent reached the maximum iteration limit")

        execution.status = "succeeded"
        execution.output = {"text": final_text}
        execution.token_usage = usage
        execution.finished_at = utcnow()
        if conversation_id:
            db.add(
                AgentMessage(
                    workspace_id=agent.workspace_id,
                    conversation_id=conversation_id,
                    role="user",
                    content=message,
                )
            )
            db.add(
                AgentMessage(
                    workspace_id=agent.workspace_id,
                    conversation_id=conversation_id,
                    role="assistant",
                    content=final_text,
                    token_usage=usage,
                )
            )
        db.commit()
        return execution
    except (ProviderError, AgentRuntimeError, Exception) as exc:
        execution.status = "failed"
        execution.error = str(exc)
        execution.token_usage = usage
        execution.finished_at = utcnow()
        db.commit()
        return execution


def _default_tool(db: Session, agent: Agent, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "memory_write":
        memory = AgentMemory(workspace_id=agent.workspace_id, agent_id=agent.id, content=str(args.get("content", "")))
        db.add(memory)
        db.flush()
        return {"stored": True, "id": str(memory.id)}
    if name == "memory_read":
        rows = (
            db.query(AgentMemory)
            .filter(AgentMemory.agent_id == agent.id, AgentMemory.workspace_id == agent.workspace_id)
            .order_by(AgentMemory.created_at.desc())
            .limit(10)
            .all()
        )
        return {"memories": [row.content for row in rows]}
    if name == "http_request":
        from app.nodes.implementations import execute_http

        ctx = NodeContext(
            workspace_id=str(agent.workspace_id),
            execution_id="agent",
            node_id="tool",
            parameters={"url": args.get("url"), "method": args.get("method", "GET"), "failOnHttpError": False},
            credential=None,
            input_items=[{"json": {}}],
            settings={},
        )
        result = execute_http(ctx)
        return result.items[0]["json"]
    if name == "send_message":
        raise AgentRuntimeError("send_message requires an integration executor")
    raise AgentRuntimeError(f"Unknown tool: {name}")


TEAM_ROLES = ["supervisor", "research", "analysis", "execution", "verification"]


def run_team(db: Session, team: AgentTeam, task: str, execution: AgentExecution | None = None) -> AgentExecution:
    execution = execution or AgentExecution(
        workspace_id=team.workspace_id,
        team_id=team.id,
        status="running",
        input={"task": task},
        started_at=utcnow(),
    )
    if execution.id is None:
        db.add(execution)
        db.flush()

    members = team.members or {}
    hops = 0
    transcript: list[dict[str, Any]] = []
    shared = {"task": task, "findings": [], "result": None, "verified": False}

    def load_agent(role: str) -> Agent:
        agent_id = members.get(role)
        if not agent_id:
            raise AgentRuntimeError(f"Team is missing role: {role}")
        agent = db.get(Agent, UUID(str(agent_id)))
        if agent is None or agent.workspace_id != team.workspace_id:
            raise AgentRuntimeError(f"Team role {role} is not available")
        return agent

    try:
        supervisor = load_agent("supervisor")
        plan_exec = run_agent(
            db,
            agent=supervisor,
            message=f"Decompose this task into research, analysis, execution, and verification steps. Task: {task}",
            execution=AgentExecution(
                workspace_id=team.workspace_id,
                agent_id=supervisor.id,
                team_id=team.id,
                status="running",
                input={"task": task, "role": "supervisor"},
                started_at=utcnow(),
            ),
        )
        hops += 1
        transcript.append({"from": "supervisor", "type": "plan", "content": (plan_exec.output or {}).get("text")})

        for role in ["research", "analysis", "execution", "verification"]:
            if hops >= team.max_hops:
                raise AgentRuntimeError("Team exceeded the hop limit")
            # Members never delegate further, so each delegation is one level deep.
            if team.max_delegation_depth < 1:
                raise AgentRuntimeError("Team exceeded the delegation depth")
            agent = load_agent(role)
            prompt = (
                f"Role: {role}\nTask: {task}\nShared state: {json.dumps(shared)}\n"
                "Return a concise result for the supervisor. Do not delegate further."
            )
            step = run_agent(
                db,
                agent=agent,
                message=prompt,
                execution=AgentExecution(
                    workspace_id=team.workspace_id,
                    agent_id=agent.id,
                    team_id=team.id,
                    status="running",
                    input={"role": role, "task": task},
                    started_at=utcnow(),
                ),
            )
            hops += 1
            text = (step.output or {}).get("text") or step.error or ""
            transcript.append({"from": role, "type": "result", "content": text, "status": step.status})
            if step.status != "succeeded":
                raise AgentRuntimeError(f"{role} agent failed: {step.error}")
            if role == "research":
                shared["findings"].append(text)
            elif role == "execution":
                shared["result"] = text
            elif role == "verification":
                shared["verified"] = "fail" not in text.lower()

        if not shared["verified"]:
            raise AgentRuntimeError("Verification agent rejected the result")

        execution.status = "succeeded"
        execution.output = {"shared": shared, "transcript": transcript, "hops": hops}
        execution.finished_at = utcnow()
        db.commit()
        return execution
    except Exception as exc:
        execution.status = "failed"
        execution.error = str(exc)
        execution.output = {"shared": shared, "transcript": transcript, "hops": hops}
        execution.finished_at = utcnow()
        db.commit()
        return execution
