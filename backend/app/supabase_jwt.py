"""Verify Supabase access tokens and map them onto NEXUS users.

Authorization never uses user-editable metadata. The verified `sub` claim is the
only identity key. user_metadata.display_name is used only as a display label
when a new user is provisioned.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import httpx
import jwt
from jwt import InvalidTokenError, PyJWKClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import User, Workspace, WorkspaceMembership
from app.services.audit import write_audit

ASYMMETRIC_ALGS = ("ES256", "RS256")
UNUSABLE_PASSWORD = "!supabase"

_jwks_client: PyJWKClient | None = None
_jwks_url: str | None = None


class SupabaseAuthError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def supabase_configured() -> bool:
    return get_settings().supabase_enabled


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
    return get_settings().supabase_url.strip().rstrip("/") + "/auth/v1"


def _jwks() -> PyJWKClient:
    global _jwks_client, _jwks_url
    url = _issuer() + "/.well-known/jwks.json"
    if _jwks_client is None or _jwks_url != url:
        _jwks_client = PyJWKClient(url, cache_jwk_set=True, lifespan=300, timeout=10)
        _jwks_url = url
    return _jwks_client


def reset_jwks_client() -> None:
    global _jwks_client, _jwks_url
    _jwks_client = None
    _jwks_url = None


def verify_supabase_jwt(token: str) -> dict[str, Any]:
    settings = get_settings()
    if not supabase_configured() or settings.auth_config_errors():
        raise InvalidTokenError("Supabase authentication is not configured")
    try:
        header = jwt.get_unverified_header(token)
        algorithm = header.get("alg")
        if algorithm not in ASYMMETRIC_ALGS or not header.get("kid"):
            raise InvalidTokenError("Invalid token")
        signing_key = _jwks().get_signing_key_from_jwt(token)
        key_algorithm = getattr(signing_key, "algorithm_name", None)
        if key_algorithm and key_algorithm != algorithm:
            raise InvalidTokenError("Invalid token")
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=[algorithm],
            audience=settings.supabase_jwt_audience,
            issuer=_issuer(),
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
        UUID(str(payload["sub"]))
    except Exception as exc:
        raise InvalidTokenError("Invalid token") from exc
    if payload.get("role") != "authenticated" or payload.get("is_anonymous") is True:
        raise InvalidTokenError("Invalid token")
    return payload


def fetch_supabase_user(access_token: str) -> dict[str, Any]:
    settings = get_settings()
    url = _issuer() + "/user"
    headers = {"Authorization": f"Bearer {access_token}", "apikey": settings.supabase_publishable_key.strip()}
    try:
        response = httpx.get(url, headers=headers, timeout=10.0)
    except httpx.HTTPError as exc:
        raise SupabaseAuthError(503, "Authentication service unavailable") from exc
    if response.status_code >= 500 or response.status_code == 429:
        raise SupabaseAuthError(503, "Authentication service unavailable")
    if response.status_code != 200:
        raise SupabaseAuthError(401, "Invalid token")
    try:
        data = response.json()
    except ValueError as exc:
        raise SupabaseAuthError(503, "Authentication service unavailable") from exc
    if not isinstance(data, dict) or not data.get("id"):
        raise SupabaseAuthError(401, "Invalid token")
    return data


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "workspace"
    return f"{base}-{uuid4().hex[:12]}"


def clean_display_name(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch for ch in value if unicodedata.category(ch)[0] != "C")
    return cleaned.strip()[:200].strip()


def _display_name(email: str, auth_user: dict[str, Any]) -> str:
    metadata = auth_user.get("user_metadata")
    supplied = clean_display_name(metadata.get("display_name")) if isinstance(metadata, dict) else ""
    if supplied:
        return supplied
    return clean_display_name(email.split("@", 1)[0]) or "NEXUS user"


def _is_banned(auth_user: dict[str, Any]) -> bool:
    banned_until = auth_user.get("banned_until")
    if not banned_until:
        return False
    try:
        until = datetime.fromisoformat(str(banned_until).replace("Z", "+00:00"))
    except ValueError:
        return True
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return until > datetime.now(timezone.utc)


def provision_supabase_user(db: Session, payload: dict[str, Any], auth_user: dict[str, Any]) -> User:
    subject = UUID(str(payload["sub"]))
    if str(auth_user.get("id")) != str(subject):
        raise SupabaseAuthError(401, "Invalid token")
    if auth_user.get("is_anonymous") is True or auth_user.get("deleted_at") or _is_banned(auth_user):
        raise SupabaseAuthError(401, "Invalid token")
    email = str(auth_user.get("email") or "").strip().lower()
    if not email:
        raise SupabaseAuthError(401, "Invalid token")
    if not auth_user.get("email_confirmed_at"):
        raise SupabaseAuthError(403, "Email verification required")

    user = db.query(User).filter(User.supabase_user_id == subject).one_or_none()
    if user is None:
        # An existing account with the same email is never linked automatically.
        if db.query(User).filter((User.email == email) | (User.id == subject)).first() is not None:
            raise SupabaseAuthError(409, "This email belongs to an existing NEXUS account that must be migrated")
        user = User(
            id=subject,
            email=email,
            password_hash=UNUSABLE_PASSWORD,
            display_name=_display_name(email, auth_user),
            is_active=True,
            supabase_user_id=subject,
            email_verified=True,
        )
        db.add(user)
        try:
            db.flush()
            workspace = Workspace(name=f"{user.display_name[:180]}'s workspace", slug=_slug(user.display_name), settings={})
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
            db.commit()
        except IntegrityError:
            db.rollback()
            user = db.query(User).filter(User.supabase_user_id == subject).one_or_none()
            if user is None:
                raise SupabaseAuthError(409, "This email belongs to an existing NEXUS account that must be migrated")
    if not user.is_active:
        raise SupabaseAuthError(401, "Invalid token")
    changed = False
    if not user.email_verified:
        user.email_verified = True
        changed = True
    if user.email != email:
        if db.query(User).filter(User.email == email, User.id != user.id).first() is not None:
            raise SupabaseAuthError(409, "This email belongs to another NEXUS account")
        user.email = email
        changed = True
    if changed:
        db.commit()
    return user


def authenticate_supabase_token(db: Session, token: str) -> User:
    payload = verify_supabase_jwt(token)
    auth_user = fetch_supabase_user(token)
    return provision_supabase_user(db, payload, auth_user)
