from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.nodes.registry import catalog
from app.engine.sandbox import isolation_capabilities
from app.queue import redis_ok

router = APIRouter(tags=["system"])


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    settings = get_settings()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": db_ok,
        "redis": redis_ok(),
        "environment": settings.nexus_env,
        "mockIntegrations": settings.nexus_allow_mock_integrations,
        "sandbox": isolation_capabilities(),
        "userCodeRequiresContainer": True,
        "auth": {
            "local": settings.local_auth_enabled and not settings.auth_config_errors(),
            "supabase": settings.supabase_enabled and not settings.auth_config_errors(),
        },
    }


@router.get("/nodes")
def nodes():
    return catalog()
