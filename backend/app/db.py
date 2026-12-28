from collections.abc import Generator
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.types import Uuid

from app.config import get_settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id():
    return uuid4()


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


settings = get_settings()


def _engine_options(url: str) -> dict:
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {
        "connect_args": {"connect_timeout": 10},
        "pool_size": settings.nexus_db_pool_size,
        "max_overflow": settings.nexus_db_max_overflow,
        "pool_recycle": 1800,
    }


engine = create_engine(settings.database_url, pool_pre_ping=True, **_engine_options(settings.database_url))
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db() -> Generator:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def reconfigure_engine(url: str) -> None:
    global engine, SessionLocal
    engine = create_engine(url, pool_pre_ping=True, **_engine_options(url))
    SessionLocal.configure(bind=engine)
