from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User, Workspace, WorkspaceMembership
from app.rls import bind_user, bind_workspace
from app.security import decode_access_token
from app.supabase_jwt import (
    SupabaseAuthError,
    authenticate_supabase_token,
    is_supabase_token,
    supabase_configured,
)

bearer = HTTPBearer(auto_error=False)

ROLE_ORDER = {"viewer": 1, "editor": 2, "admin": 3, "owner": 4}


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if creds is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    settings = get_settings()
    if settings.auth_config_errors():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Authentication is not configured")
    token = creds.credentials
    if is_supabase_token(token):
        if not supabase_configured():
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        try:
            user = authenticate_supabase_token(db, token)
        except SupabaseAuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        except InvalidTokenError:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    else:
        if not settings.local_auth_enabled:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        try:
            payload = decode_access_token(token)
            user_id = UUID(payload["sub"])
        except (InvalidTokenError, KeyError, ValueError, TypeError):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        user = db.get(User, user_id)
        if user is None or not user.is_active or user.supabase_user_id is not None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    bind_user(db, user.id)
    return user


def get_membership(
    workspace_id: UUID,
    user: User,
    db: Session,
    minimum: str = "viewer",
) -> WorkspaceMembership:
    membership = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user.id,
        )
        .one_or_none()
    )
    if membership is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    if ROLE_ORDER.get(membership.role, 0) < ROLE_ORDER[minimum]:
        raise HTTPException(status_code=403, detail="Insufficient workspace role")
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    bind_workspace(db, user.id, workspace_id)
    return membership
