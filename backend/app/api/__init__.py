from fastapi import APIRouter

from app.api import agents, auth, credentials, executions, integrations, system, workflows, workspaces

api_router = APIRouter(prefix="/api")
api_router.include_router(auth.router)
api_router.include_router(workspaces.router)
api_router.include_router(workflows.router)
api_router.include_router(executions.router)
api_router.include_router(credentials.router)
api_router.include_router(integrations.router)
api_router.include_router(agents.router)
api_router.include_router(system.router)
