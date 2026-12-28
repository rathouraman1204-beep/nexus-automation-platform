import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_router
from app.api.hooks import router as hooks_router
from app.config import get_settings
from app import db as db_module
from app.db import Base, SessionLocal
from app.integrations.registry import CONNECTORS
from app.logging_setup import configure_logging, log_event
from app.models import Integration
from app.rls import ensure_rls

logger = configure_logging("api")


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
    if settings.is_production:
        from app.deploy import database_errors

        production_errors = settings.production_config_errors()
        if production_errors:
            raise RuntimeError("Invalid production configuration: " + "; ".join(production_errors))
        schema_errors = database_errors(db_module.engine)
        if schema_errors:
            raise RuntimeError("Database is not ready: " + "; ".join(schema_errors))
    else:
        Base.metadata.create_all(bind=db_module.engine)
        ensure_rls(db_module.engine)
    seed_integrations()
    log_event(logger, "api started", environment=settings.nexus_env)
    yield
    log_event(logger, "api stopped")


settings = get_settings()
docs = {"docs_url": None, "redoc_url": None, "openapi_url": None} if settings.is_production else {}
app = FastAPI(title="NEXUS", version="0.1.0", lifespan=lifespan, **docs)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started = time.monotonic()
    response = await call_next(request)
    route = request.scope.get("route")
    path = getattr(route, "path", "unmatched")
    if path not in {"/api/health", "/api/ready"}:
        log_event(
            logger,
            "request",
            method=request.method,
            route=path,
            status=response.status_code,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
    return response


app.include_router(api_router)
app.include_router(hooks_router)


@app.get("/")
def root():
    return {"name": "NEXUS", "health": "/api/health"} if settings.is_production else {"name": "NEXUS", "docs": "/docs"}
