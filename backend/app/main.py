from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_router
from app.api.hooks import router as hooks_router
from app.config import get_settings
from app import db as db_module
from app.db import Base, SessionLocal
from app.integrations.registry import CONNECTORS
from app.models import Integration
from app.rls import ensure_rls


def seed_integrations() -> None:
    db = SessionLocal()
    try:
        for connector in CONNECTORS.values():
            existing = db.get(Integration, connector.key)
            if existing is None:
                db.add(
                    Integration(
                        key=connector.key,
                        name=connector.name,
                        category=connector.category,
                        auth_types=connector.auth_types,
                        documentation=connector.documentation,
                    )
                )
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.is_production and (settings.nexus_secret_key in {"", "dev-only-change-me"} or not settings.nexus_encryption_key):
        raise RuntimeError("Production requires NEXUS_SECRET_KEY and NEXUS_ENCRYPTION_KEY")
    auth_errors = settings.auth_config_errors()
    if auth_errors:
        raise RuntimeError("Invalid authentication configuration: " + "; ".join(auth_errors))
    if settings.is_production and db_module.engine.dialect.name != "postgresql":
        raise RuntimeError("Production requires PostgreSQL")
    Base.metadata.create_all(bind=db_module.engine)
    ensure_rls(db_module.engine)
    seed_integrations()
    yield


settings = get_settings()
app = FastAPI(title="NEXUS", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)
app.include_router(hooks_router)


@app.get("/")
def root():
    return {"name": "NEXUS", "docs": "/docs"}
