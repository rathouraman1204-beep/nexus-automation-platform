import secrets
from datetime import timedelta
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db, utcnow
from app.deps import get_current_user, get_membership
from app.integrations.registry import get_connector, list_connectors
from app.models import Credential, OAuthState, User
from app.rls import bind_user
from app.security import encrypt_payload
from app.services.audit import write_audit

router = APIRouter(tags=["integrations"])


@router.get("/integrations")
def catalog():
    return list_connectors()


@router.get("/integrations/{key}")
def detail(key: str):
    connector = get_connector(key)
    if connector is None:
        raise HTTPException(status_code=404, detail="Integration not found")
    return connector.to_public()


@router.get("/workspaces/{workspace_id}/integrations")
def workspace_integrations(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    credentials = db.query(Credential).filter(Credential.workspace_id == workspace_id).all()
    by_key: dict[str, list] = {}
    for item in credentials:
        by_key.setdefault(item.integration_key, []).append(
            {"id": str(item.id), "name": item.name, "status": item.status, "account": (item.extra or {}).get("account"), "mock": bool((item.extra or {}).get("mock"))}
        )
    result = []
    for connector in list_connectors():
        linked = by_key.get(connector["key"], [])
        live = any(item["status"] == "connected" and not item.get("mock") for item in linked)
        mock = any(item["status"] == "connected" and item.get("mock") for item in linked)
        result.append({**connector, "credentials": linked, "connected": live, "mockConnected": mock})
    return result


@router.post("/workspaces/{workspace_id}/integrations/{key}/oauth/start")
def oauth_start(workspace_id: UUID, key: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "admin")
    connector = get_connector(key)
    if connector is None or "oauth2" not in connector.auth_types:
        raise HTTPException(status_code=400, detail="OAuth is not available for this integration")
    settings = get_settings()
    client_id = {
        "gmail": settings.google_client_id,
        "google_drive": settings.google_client_id,
        "google_sheets": settings.google_client_id,
        "github": settings.github_client_id,
        "slack": settings.slack_client_id,
        "notion": settings.notion_client_id,
        "discord": settings.discord_client_id,
    }.get(key, "")
    if not client_id:
        raise HTTPException(status_code=400, detail="OAuth client is not configured for this integration")
    state = secrets.token_urlsafe(24)
    redirect_uri = f"{settings.nexus_public_url.rstrip('/')}/api/oauth/callback"
    db.add(
        OAuthState(
            state=state,
            workspace_id=workspace_id,
            user_id=user.id,
            integration_key=key,
            redirect_uri=redirect_uri,
            expires_at=utcnow() + timedelta(minutes=10),
        )
    )
    db.commit()
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
        "scope": " ".join(connector.oauth.get("scopes") or []),
    }
    return {"authorizationUrl": f"{connector.oauth['authorizationUrl']}?{urlencode(params)}", "state": state}


@router.get("/oauth/callback")
def oauth_callback(code: str = Query(...), state: str = Query(...), db: Session = Depends(get_db)):
    row = db.get(OAuthState, state)
    if row is None or row.consumed_at is not None or row.expires_at < utcnow():
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    row.consumed_at = utcnow()
    db.commit()
    owner = db.get(User, row.user_id)
    if owner is None or not owner.is_active:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    bind_user(db, owner.id)
    get_membership(row.workspace_id, owner, db, "admin")
    connector = get_connector(row.integration_key)
    if connector is None:
        raise HTTPException(status_code=400, detail="Unknown integration")
    settings = get_settings()
    client_id, client_secret = {
        "gmail": (settings.google_client_id, settings.google_client_secret),
        "google_drive": (settings.google_client_id, settings.google_client_secret),
        "google_sheets": (settings.google_client_id, settings.google_client_secret),
        "github": (settings.github_client_id, settings.github_client_secret),
        "slack": (settings.slack_client_id, settings.slack_client_secret),
        "notion": (settings.notion_client_id, settings.notion_client_secret),
        "discord": (settings.discord_client_id, settings.discord_client_secret),
    }.get(row.integration_key, ("", ""))
    token_url = connector.oauth.get("tokenUrl")
    with httpx.Client(timeout=20) as client:
        response = client.post(
            token_url,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": row.redirect_uri,
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )
    if response.status_code >= 400:
        db.commit()
        raise HTTPException(status_code=400, detail="OAuth token exchange failed")
    token_payload = response.json()
    access_token = token_payload.get("access_token")
    if not access_token:
        db.commit()
        raise HTTPException(status_code=400, detail="OAuth provider did not return an access token")
    credential = Credential(
        workspace_id=row.workspace_id,
        name=f"{connector.name} OAuth",
        integration_key=row.integration_key,
        auth_type="oauth2",
        encrypted_payload=encrypt_payload(
            {
                "access_token": access_token,
                "refresh_token": token_payload.get("refresh_token"),
                "token_type": token_payload.get("token_type"),
            }
        ),
        extra={"oauth": True},
        status="untested",
        created_by=row.user_id,
    )
    db.add(credential)
    db.flush()
    try:
        result = connector.test_connection({"access_token": access_token})
        credential.status = "connected"
        credential.extra = {"oauth": True, "account": result.get("account")}
        credential.last_tested_at = utcnow()
    except Exception:
        credential.status = "error"
    write_audit(db, action="oauth.connect", resource_type="credential", resource_id=str(credential.id), workspace_id=row.workspace_id, actor_user_id=row.user_id)
    db.commit()
    return {"ok": credential.status == "connected", "status": credential.status, "credentialId": str(credential.id)}
