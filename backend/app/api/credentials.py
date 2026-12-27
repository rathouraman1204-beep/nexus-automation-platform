from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.deps import get_current_user, get_membership
from app.integrations.registry import get_connector
from app.models import Credential, User
from app.security import decrypt_payload, encrypt_payload, redact
from app.services.audit import write_audit

router = APIRouter(tags=["credentials"])


class CredentialBody(BaseModel):
    name: str = Field(min_length=1)
    integration_key: str
    auth_type: str
    payload: dict


def public_credential(item: Credential) -> dict:
    return {
        "id": str(item.id),
        "name": item.name,
        "integrationKey": item.integration_key,
        "authType": item.auth_type,
        "status": item.status,
        "metadata": item.extra,
        "lastTestedAt": item.last_tested_at.isoformat() if item.last_tested_at else None,
        "createdAt": item.created_at.isoformat(),
    }


@router.get("/workspaces/{workspace_id}/credentials")
def list_credentials(workspace_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    rows = db.query(Credential).filter(Credential.workspace_id == workspace_id).order_by(Credential.created_at.desc()).all()
    return [public_credential(row) for row in rows]


@router.post("/workspaces/{workspace_id}/credentials")
def create_credential(workspace_id: UUID, body: CredentialBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "admin")
    if get_connector(body.integration_key) is None and body.integration_key not in {"http", "model"}:
        raise HTTPException(status_code=400, detail="Unknown integration")
    item = Credential(
        workspace_id=workspace_id,
        name=body.name,
        integration_key=body.integration_key,
        auth_type=body.auth_type,
        encrypted_payload=encrypt_payload(body.payload),
        extra={"fields": sorted(body.payload.keys()), "mock": bool(body.payload.get("mock"))},
        status="untested",
        created_by=user.id,
    )
    db.add(item)
    write_audit(db, action="credential.create", resource_type="credential", resource_id=str(item.id), workspace_id=workspace_id, actor_user_id=user.id, data={"integration": body.integration_key})
    db.commit()
    db.refresh(item)
    return public_credential(item)


@router.post("/workspaces/{workspace_id}/credentials/{credential_id}/test")
def test_credential(workspace_id: UUID, credential_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "admin")
    item = db.get(Credential, credential_id)
    if item is None or item.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Credential not found")
    connector = get_connector(item.integration_key)
    payload = decrypt_payload(item.encrypted_payload)
    try:
        if connector is None:
            raise RuntimeError("This credential type has no live connection test")
        result = connector.test_connection(payload)
        item.status = "connected"
        item.extra = {**(item.extra or {}), "account": result.get("account"), "lastTest": "ok", "mock": bool(payload.get("mock"))}
        item.last_tested_at = utcnow()
        db.commit()
        return {"ok": True, "status": item.status, "account": result.get("account"), "credential": public_credential(item)}
    except Exception as exc:
        item.status = "error"
        item.extra = {**(item.extra or {}), "lastTest": "error"}
        item.last_tested_at = utcnow()
        db.commit()
        return {"ok": False, "status": item.status, "error": str(exc), "credential": public_credential(item)}


@router.delete("/workspaces/{workspace_id}/credentials/{credential_id}")
def delete_credential(workspace_id: UUID, credential_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db, "admin")
    item = db.get(Credential, credential_id)
    if item is None or item.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Credential not found")
    db.delete(item)
    write_audit(db, action="credential.delete", resource_type="credential", resource_id=str(credential_id), workspace_id=workspace_id, actor_user_id=user.id)
    db.commit()
    return {"ok": True}


@router.get("/workspaces/{workspace_id}/credentials/{credential_id}")
def get_credential(workspace_id: UUID, credential_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_membership(workspace_id, user, db)
    item = db.get(Credential, credential_id)
    if item is None or item.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Credential not found")
    payload = public_credential(item)
    payload["secretPreview"] = redact({"payload": "hidden"})
    return payload
