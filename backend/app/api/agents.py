from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents.runtime import TEAM_ROLES, run_agent, run_team
from app.db import get_db
from app.deps import get_current_user, get_membership
from app.models import Agent, AgentConversation, AgentExecution, AgentMessage, AgentTeam, AgentTool, User

router = APIRouter(tags=["agents"])


class AgentBody(BaseModel):
    name: str
    description: str = ""
    instructions: str = ""
    provider: str = "local"
    model: str = "local"
    model_config_json: dict = Field(default_factory=dict, alias="modelConfig")
    memory_config: dict = Field(default_factory=lambda: {"enabled": True})
    max_iterations: int = 8
    timeout_seconds: int = 120
    permissions: dict = Field(default_factory=dict)
    tools: list[str] = Field(default_factory=list)

    model_config = {"populate_by_name": True}


class AgentPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    instructions: str | None = None
    provider: str | None = None
    model: str | None = None
    status: str | None = None
    max_iterations: int | None = None
    permissions: dict | None = None
    tools: list[str] | None = None


class ChatBody(BaseModel):
    message: str
    conversation_id: UUID | None = None


class TeamBody(BaseModel):
    name: str
    description: str = ""
    members: dict
    max_delegation_depth: int = 3
    max_hops: int = 8


def serialize_agent(db: Session, agent: Agent) -> dict:
    tools = db.query(AgentTool).filter(AgentTool.agent_id == agent.id, AgentTool.workspace_id == agent.workspace_id).all()
    return {
        "id": str(agent.id),
        "name": agent.name,
        "description": agent.description,
        "instructions": agent.instructions,
        "provider": agent.provider,
        "model": agent.model,
        "modelConfig": agent.model_config_json,
        "memoryConfig": agent.memory_config,
        "maxIterations": agent.max_iterations,
        "timeoutSeconds": agent.timeout_seconds,
        "permissions": agent.permissions,
        "status": agent.status,
        "tools": [tool.tool_key for tool in tools],
        "updatedAt": agent.updated_at.isoformat(),
    }


@router.get("/workspaces/{workspace_id}/agents")
def list_agents(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    rows = db.query(Agent).filter(Agent.workspace_id == workspace_id).order_by(Agent.updated_at.desc()).all()
    return [serialize_agent(db, row) for row in rows]


@router.post("/workspaces/{workspace_id}/agents")
def create_agent(workspace_id: UUID, body: AgentBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    agent = Agent(
        workspace_id=workspace_id,
        name=body.name,
        description=body.description,
        instructions=body.instructions,
        provider=body.provider,
        model=body.model,
        model_config_json=body.model_config_json,
        memory_config=body.memory_config,
        max_iterations=body.max_iterations,
        timeout_seconds=body.timeout_seconds,
        permissions=body.permissions,
        created_by=user.id,
    )
    db.add(agent)
    db.flush()
    for tool in body.tools:
        db.add(AgentTool(workspace_id=workspace_id, agent_id=agent.id, tool_key=tool, requires_approval=tool == "send_message"))
    db.commit()
    return serialize_agent(db, agent)


@router.get("/workspaces/{workspace_id}/agents/{agent_id}")
def get_agent(workspace_id: UUID, agent_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    agent = db.get(Agent, agent_id)
    if agent is None or agent.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Agent not found")
    payload = serialize_agent(db, agent)
    conversations = db.query(AgentConversation).filter(AgentConversation.agent_id == agent.id, AgentConversation.workspace_id == workspace_id).order_by(AgentConversation.updated_at.desc()).all()
    executions = db.query(AgentExecution).filter(AgentExecution.agent_id == agent.id, AgentExecution.workspace_id == workspace_id).order_by(AgentExecution.created_at.desc()).limit(20).all()
    payload["conversations"] = [{"id": str(item.id), "title": item.title, "updatedAt": item.updated_at.isoformat()} for item in conversations]
    payload["executions"] = [
        {"id": str(item.id), "status": item.status, "createdAt": item.created_at.isoformat(), "tokenUsage": item.token_usage, "error": item.error}
        for item in executions
    ]
    return payload


@router.patch("/workspaces/{workspace_id}/agents/{agent_id}")
def patch_agent(workspace_id: UUID, agent_id: UUID, body: AgentPatch, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    agent = db.get(Agent, agent_id)
    if agent is None or agent.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Agent not found")
    for field in ["name", "description", "instructions", "provider", "model", "status", "permissions"]:
        value = getattr(body, field)
        if value is not None:
            setattr(agent, field, value)
    if body.max_iterations is not None:
        agent.max_iterations = body.max_iterations
    if body.tools is not None:
        db.query(AgentTool).filter(AgentTool.agent_id == agent.id, AgentTool.workspace_id == workspace_id).delete()
        for tool in body.tools:
            db.add(AgentTool(workspace_id=workspace_id, agent_id=agent.id, tool_key=tool, requires_approval=tool == "send_message"))
    db.commit()
    return serialize_agent(db, agent)


@router.post("/workspaces/{workspace_id}/agents/{agent_id}/chat")
def chat(workspace_id: UUID, agent_id: UUID, body: ChatBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    agent = db.get(Agent, agent_id)
    if agent is None or agent.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.status != "active":
        raise HTTPException(status_code=409, detail=f"Agent is {agent.status}. Activate it to chat.")
    conversation_id = body.conversation_id
    if conversation_id is None:
        conversation = AgentConversation(workspace_id=workspace_id, agent_id=agent.id, title=body.message[:80], created_by=user.id)
        db.add(conversation)
        db.flush()
        conversation_id = conversation.id
    else:
        conversation = db.get(AgentConversation, conversation_id)
        if conversation is None or conversation.workspace_id != workspace_id or conversation.agent_id != agent.id:
            raise HTTPException(status_code=404, detail="Conversation not found")
    execution = run_agent(db, agent=agent, message=body.message, conversation_id=conversation_id)
    return {
        "conversationId": str(conversation_id),
        "executionId": str(execution.id),
        "status": execution.status,
        "output": execution.output,
        "error": execution.error,
        "tokenUsage": execution.token_usage,
    }


@router.get("/workspaces/{workspace_id}/agents/{agent_id}/conversations/{conversation_id}")
def conversation(workspace_id: UUID, agent_id: UUID, conversation_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    found = db.get(AgentConversation, conversation_id)
    if found is None or found.workspace_id != workspace_id or found.agent_id != agent_id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    rows = (
        db.query(AgentMessage)
        .filter(AgentMessage.conversation_id == conversation_id, AgentMessage.workspace_id == workspace_id)
        .order_by(AgentMessage.created_at.asc())
        .all()
    )
    return [{"id": str(row.id), "role": row.role, "content": row.content, "createdAt": row.created_at.isoformat()} for row in rows]


@router.get("/workspaces/{workspace_id}/teams")
def list_teams(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    rows = db.query(AgentTeam).filter(AgentTeam.workspace_id == workspace_id).all()
    return [
        {
            "id": str(row.id),
            "name": row.name,
            "description": row.description,
            "members": row.members,
            "status": row.status,
            "maxHops": row.max_hops,
            "maxDelegationDepth": row.max_delegation_depth,
        }
        for row in rows
    ]


@router.post("/workspaces/{workspace_id}/teams")
def create_team(workspace_id: UUID, body: TeamBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    missing = [role for role in TEAM_ROLES if role not in body.members]
    if missing:
        raise HTTPException(status_code=400, detail=f"Team is missing roles: {', '.join(missing)}")
    for member_id in body.members.values():
        try:
            member = db.get(Agent, UUID(str(member_id)))
        except ValueError:
            member = None
        if member is None or member.workspace_id != workspace_id:
            raise HTTPException(status_code=404, detail="Team member agent not found")
    team = AgentTeam(
        workspace_id=workspace_id,
        name=body.name,
        description=body.description,
        members=body.members,
        max_delegation_depth=body.max_delegation_depth,
        max_hops=body.max_hops,
    )
    db.add(team)
    db.commit()
    return {"id": str(team.id), "name": team.name, "members": team.members}


@router.post("/workspaces/{workspace_id}/teams/{team_id}/run")
def run_team_route(workspace_id: UUID, team_id: UUID, body: ChatBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "editor")
    team = db.get(AgentTeam, team_id)
    if team is None or team.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Team not found")
    execution = run_team(db, team, body.message)
    return {"id": str(execution.id), "status": execution.status, "output": execution.output, "error": execution.error}


@router.get("/agent-tools")
def tools():
    from app.agents.tools import BUILTIN_TOOLS

    return list(BUILTIN_TOOLS.values())
