"""Verify Supabase access tokens and map them onto NEXUS users.

Authorization never uses user-editable metadata. The verified `sub` claim is the
only identity key. Email comes from the verified token or the Auth user record.
"""

from __future__ import annotations

import re
import time
from typing import Any
from uuid import UUID, uuid4

import httpx
import jwt
from jwt import InvalidTokenError, PyJWKClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import User, Workspace, WorkspaceMembership
from app.security import hash_password
from app.services.audit import write_audit

ASYMMETRIC_ALGS = ("ES256", "RS256", "ES384", "RS384", "ES512", "RS512")

_jwks_client: PyJWKClient | None = None
_jwks_url: str | None = None


class SupabaseAuthError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def supabase_configured() -> bool:
    settings = get_settings()
    return bool(settings.supabase_url.strip())


def token_algorithm(token: str) -> str | None:
    try:
        header = jwt.get_unverified_header(token)
    except Exception:
        return None
    alg = header.get("alg")
    return str(alg) if alg else None


def is_supabase_token(token: str) -> bool:
    return token_algorithm(token) in ASYMMETRIC_ALGS


def _issuer() -> str:
    settings = get_settings()
    if settings.supabase_jwt_issuer.strip():
        return settings.supabase_jwt_issuer.rstrip("/")
    return settings.supabase_url.rstrip("/") + "/auth/v1"


def _jwks() -> PyJWKClient:
    global _jwks_client, _jwks_url
    settings = get_settings()
    url = settings.supabase_jwks_url.strip() or (_issuer() + "/.well-known/jwks.json")
    if _jwks_client is None or _jwks_url != url:
        _jwks_client = PyJWKClient(url, cache_jwk_set=True, lifespan=300)
        _jwks_url = url
    return _jwks_client


def reset_jwks_client() -> None:
    global _jwks_client, _jwks_url
    _jwks_client = None
    _jwks_url = None


def verify_supabase_jwt(token: str) -> dict[str, Any]:
    settings = get_settings()
    if not supabase_configured():
        raise InvalidTokenError("Supabase authentication is not configured")
    try:
        signing_key = _jwks().get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=list(ASYMMETRIC_ALGS),
            audience=settings.supabase_jwt_audience,
            issuer=_issuer(),
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except Exception as exc:
        raise InvalidTokenError("Invalid token") from exc
    subject = str(payload.get("sub") or "").strip()
    if not subject:
        raise InvalidTokenError("Invalid token")
    try:
        UUID(subject)
    except ValueError as exc:
        raise InvalidTokenError("Invalid token") from exc
    audience = payload.get("aud")
    expected = settings.supabase_jwt_audience
    if isinstance(audience, list):
        if expected not in audience:
            raise InvalidTokenError("Invalid token")
    elif audience != expected:
        raise InvalidTokenError("Invalid token")
    if payload.get("iss") != _issuer():
        raise InvalidTokenError("Invalid token")
    return payload


def fetch_supabase_user(access_token: str) -> dict[str, Any]:
    settings = get_settings()
    url = settings.supabase_url.rstrip("/") + "/auth/v1/user"
    headers = {"Authorization": f"Bearer {access_token}"}
    if settings.supabase_publishable_key.strip():
        headers["apikey"] = settings.supabase_publishable_key.strip()
    try:
        response = httpx.get(url, headers=headers, timeout=10.0)
    except httpx.HTTPError as exc:
        raise SupabaseAuthError(401, "Invalid token") from exc
    if response.status_code != 200:
        raise SupabaseAuthError(401, "Invalid token")
    data = response.json()
    if not isinstance(data, dict) or not data.get("id"):
        raise SupabaseAuthError(401, "Invalid token")
    return data


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"
    return f"{base}-{uuid4().hex[:6]}"


def _display_name(email: str) -> str:
    local = email.split("@", 1)[0].strip() or "NEXUS user"
    return local[:200]


def provision_supabase_user(db: Session, payload: dict[str, Any], auth_user: dict[str, Any]) -> User:
    subject = UUID(str(payload["sub"]))
    if str(auth_user.get("id")) != str(subject):
        raise SupabaseAuthError(401, "Invalid token")
    email = str(auth_user.get("email") or payload.get("email") or "").strip().lower()
    if not email:
        raise SupabaseAuthError(401, "Invalid token")
    confirmed = auth_user.get("email_confirmed_at") or auth_user.get("confirmed_at")
    if not confirmed:
        raise SupabaseAuthError(403, "Email verification required")

    user = db.query(User).filter(User.supabase_user_id == subject).one_or_none()
    if user is None:
        existing = db.query(User).filter(User.email == email).one_or_none()
        if existing is not None:
            if existing.supabase_user_id and existing.supabase_user_id != subject:
                raise SupabaseAuthError(409, "Email is already linked to another identity")
            existing.supabase_user_id = subject
            existing.email_verified = True
            user = existing
        else:
            user = User(
                email=email,
                password_hash=hash_password(uuid4().hex + uuid4().hex),
                display_name=_display_name(email),
                is_active=True,
                supabase_user_id=subject,
                email_verified=True,
            )
            db.add(user)
            db.flush()
            workspace = Workspace(name=f"{user.display_name}'s workspace", slug=_slug(user.display_name), settings={})
            db.add(workspace)
            db.flush()
            db.add(WorkspaceMembership(workspace_id=workspace.id, user_id=user.id, role="owner"))
            write_audit(
                db,
                action="auth.supabase_provision",
                resource_type="user",
                resource_id=str(user.id),
                actor_user_id=user.id,
                workspace_id=workspace.id,
            )
    if not user.is_active:
        raise SupabaseAuthError(401, "Invalid token")
    user.email_verified = True
    db.commit()
    db.refresh(user)
    return user


def authenticate_supabase_token(db: Session, token: str) -> User:
    payload = verify_supabase_jwt(token)
    auth_user = fetch_supabase_user(token)
    return provision_supabase_user(db, payload, auth_user)


def utc_now_ts() -> int:
    return int(time.time())
