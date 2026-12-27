from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import AuditEvent
from app.security import redact


def write_audit(
    db: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: str = "",
    workspace_id: UUID | None = None,
    actor_user_id: UUID | None = None,
    ip: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuditEvent(
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            ip=ip,
            data=redact(data or {}),
        )
    )
