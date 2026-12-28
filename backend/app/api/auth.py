import re
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import get_current_user
from app.models import User, Workspace, WorkspaceMembership
from app.rate_limit import enforce_rate_limit
from app.security import create_access_token, hash_password, verify_password
from app.services.audit import write_audit
from app.supabase_jwt import clean_display_name

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10)
    display_name: str = Field(min_length=1, max_length=200)


class LoginBody(BaseModel):
    email: EmailStr
    password: str


def _require_local_auth() -> None:
    settings = get_settings()
    if settings.auth_config_errors():
        raise HTTPException(status_code=503, detail="Authentication is not configured")
    if not settings.local_auth_enabled:
        raise HTTPException(status_code=403, detail="Local authentication is disabled")


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "workspace"
    return f"{base}-{uuid4().hex[:6]}"


def serialize_user(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "displayName": user.display_name,
        "emailVerified": bool(user.email_verified),
        "supabaseUserId": str(user.supabase_user_id) if user.supabase_user_id else None,
    }


class ProfileBody(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)


@router.post("/register")
def register(body: RegisterBody, request: Request, db: Session = Depends(get_db)):
    _require_local_auth()
    enforce_rate_limit(request, "auth", 20, 60)
    if db.query(User).filter(User.email == body.email.lower()).one_or_none():
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(email=body.email.lower(), password_hash=hash_password(body.password), display_name=body.display_name)
    db.add(user)
    db.flush()
    workspace = Workspace(name=f"{body.display_name[:180]}'s workspace", slug=_slug(body.display_name), settings={})
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMembership(workspace_id=workspace.id, user_id=user.id, role="owner"))
    write_audit(db, action="auth.register", resource_type="user", resource_id=str(user.id), actor_user_id=user.id, workspace_id=workspace.id)
    db.commit()
    token = create_access_token(user.id, user.email)
    return {"token": token, "user": serialize_user(user), "workspaceId": str(workspace.id)}


@router.post("/login")
def login(body: LoginBody, request: Request, db: Session = Depends(get_db)):
    _require_local_auth()
    enforce_rate_limit(request, "auth", 20, 60)
    user = db.query(User).filter(User.email == body.email.lower()).one_or_none()
    if user is None or not user.is_active or user.supabase_user_id is not None or not verify_password(body.password, user.password_hash):
        write_audit(db, action="auth.login_failed", resource_type="user", resource_id=body.email.lower(), ip=request.client.host if request.client else None)
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid credentials")
    membership = db.query(WorkspaceMembership).filter(WorkspaceMembership.user_id == user.id).first()
    write_audit(db, action="auth.login", resource_type="user", resource_id=str(user.id), actor_user_id=user.id, workspace_id=membership.workspace_id if membership else None)
    db.commit()
    return {
        "token": create_access_token(user.id, user.email),
        "user": serialize_user(user),
        "workspaceId": str(membership.workspace_id) if membership else None,
    }


@router.get("/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    memberships = db.query(WorkspaceMembership).filter(WorkspaceMembership.user_id == user.id).all()
    workspaces = []
    for membership in memberships:
        workspace = db.get(Workspace, membership.workspace_id)
        if workspace:
            workspaces.append({"id": str(workspace.id), "name": workspace.name, "slug": workspace.slug, "role": membership.role})
    return {"user": serialize_user(user), "workspaces": workspaces}


@router.patch("/profile")
def update_profile(body: ProfileBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    display_name = clean_display_name(body.display_name)
    if not display_name:
        raise HTTPException(status_code=422, detail="Display name is required")
    user.display_name = display_name
    write_audit(db, action="auth.profile_update", resource_type="user", resource_id=str(user.id), actor_user_id=user.id)
    db.commit()
    db.refresh(user)
    return {"user": serialize_user(user)}
