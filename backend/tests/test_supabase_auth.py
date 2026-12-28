from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from app.config import get_settings
from app.supabase_jwt import reset_jwks_client


ISSUER = "https://pbrjolwhmtccbmtgskmh.supabase.co/auth/v1"
AUDIENCE = "authenticated"


def _install_supabase(monkeypatch, private_key, public_jwk):
    monkeypatch.setenv("SUPABASE_URL", "https://pbrjolwhmtccbmtgskmh.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test")
    monkeypatch.setenv("SUPABASE_JWT_ISSUER", ISSUER)
    monkeypatch.setenv("SUPABASE_JWT_AUDIENCE", AUDIENCE)
    get_settings.cache_clear()
    reset_jwks_client()

    class FakeKey:
        key = private_key.public_key()

    class FakeClient:
        def get_signing_key_from_jwt(self, token):
            return FakeKey()

    monkeypatch.setattr("app.supabase_jwt._jwks", lambda: FakeClient())
    return public_jwk


def _token(private_key, **overrides):
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(uuid4()),
        "email": "verified@example.com",
        "role": "authenticated",
        "aud": AUDIENCE,
        "iss": ISSUER,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    payload.update(overrides)
    return jwt.encode(payload, private_key, algorithm="ES256", headers={"kid": "test-key"})


def test_supabase_jwt_maps_verified_user_and_creates_workspace(client, monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_jwk = ECAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    _install_supabase(monkeypatch, private_key, public_jwk)
    token = _token(private_key)
    subject = jwt.decode(token, options={"verify_signature": False})["sub"]

    monkeypatch.setattr(
        "app.supabase_jwt.fetch_supabase_user",
        lambda access_token: {
            "id": subject,
            "email": "verified@example.com",
            "email_confirmed_at": "2026-12-27T12:00:00Z",
            "user_metadata": {"role": "owner", "workspace_id": str(uuid4())},
        },
    )

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["user"]["email"] == "verified@example.com"
    assert body["user"]["supabaseUserId"] == subject
    assert body["workspaces"]
    workspace_id = body["workspaces"][0]["id"]
    listed = client.get("/api/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert listed.status_code == 200
    overview = client.get(f"/api/workspaces/{workspace_id}/overview", headers={"Authorization": f"Bearer {token}"})
    assert overview.status_code == 200


def test_unverified_supabase_user_is_rejected(client, monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    _install_supabase(monkeypatch, private_key, {})
    token = _token(private_key, email="pending@example.com")
    subject = jwt.decode(token, options={"verify_signature": False})["sub"]
    monkeypatch.setattr(
        "app.supabase_jwt.fetch_supabase_user",
        lambda access_token: {"id": subject, "email": "pending@example.com", "email_confirmed_at": None},
    )
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert "verification" in response.json()["detail"].lower()


def test_supabase_jwt_rejects_wrong_issuer_audience_expiry_and_subject(client, monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    _install_supabase(monkeypatch, private_key, {})
    monkeypatch.setattr(
        "app.supabase_jwt.fetch_supabase_user",
        lambda access_token: {"id": "unused", "email": "x@example.com", "email_confirmed_at": "2026-12-27T12:00:00Z"},
    )
    bad_issuer = _token(private_key, iss="https://evil.example/auth/v1")
    bad_aud = _token(private_key, aud="anon")
    expired = _token(private_key, exp=int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()))
    missing_sub = _token(private_key, sub="")
    for token in (bad_issuer, bad_aud, expired, missing_sub):
        response = client.get("/api/workspaces", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401, token


def test_supabase_jwt_rejects_token_signed_by_another_key(client, monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    other_key = ec.generate_private_key(ec.SECP256R1())
    _install_supabase(monkeypatch, private_key, {})
    token = _token(other_key)
    response = client.get("/api/workspaces", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_user_metadata_cannot_grant_another_workspace(client, monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    _install_supabase(monkeypatch, private_key, {})

    first = client.post(
        "/api/auth/register",
        json={"email": "owner-a@example.com", "password": "correct-horse", "display_name": "Owner A"},
    ).json()
    token = _token(private_key, email="intruder@example.com")
    subject = jwt.decode(token, options={"verify_signature": False})["sub"]
    monkeypatch.setattr(
        "app.supabase_jwt.fetch_supabase_user",
        lambda access_token: {
            "id": subject,
            "email": "intruder@example.com",
            "email_confirmed_at": "2026-12-27T12:00:00Z",
            "user_metadata": {"workspace_id": first["workspaceId"], "role": "owner"},
        },
    )
    leaked = client.get(
        f"/api/workspaces/{first['workspaceId']}/workflows",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert leaked.status_code == 404
    creds = client.get(
        f"/api/workspaces/{first['workspaceId']}/credentials",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert creds.status_code == 404


def test_two_supabase_users_are_isolated(client, monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    _install_supabase(monkeypatch, private_key, {})

    tokens = []
    subjects = []
    for email in ("alpha@example.com", "beta@example.com"):
        token = _token(private_key, email=email)
        tokens.append(token)
        subjects.append(jwt.decode(token, options={"verify_signature": False})["sub"])

    def fake_user(access_token):
        payload = jwt.decode(access_token, options={"verify_signature": False})
        return {
            "id": payload["sub"],
            "email": payload["email"],
            "email_confirmed_at": "2026-12-27T12:00:00Z",
        }

    monkeypatch.setattr("app.supabase_jwt.fetch_supabase_user", fake_user)
    first_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tokens[0]}"}).json()
    second_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tokens[1]}"}).json()
    workspace_a = first_me["workspaces"][0]["id"]
    created = client.post(
        f"/api/workspaces/{workspace_a}/workflows",
        headers={"Authorization": f"Bearer {tokens[0]}"},
        json={"name": "Alpha private"},
    )
    assert created.status_code == 200, created.text
    leaked = client.get(
        f"/api/workspaces/{workspace_a}/workflows/{created.json()['id']}",
        headers={"Authorization": f"Bearer {tokens[1]}"},
    )
    assert leaked.status_code == 404
    executions = client.get(
        f"/api/workspaces/{workspace_a}/executions",
        headers={"Authorization": f"Bearer {tokens[1]}"},
    )
    assert executions.status_code == 404
    assert first_me["user"]["id"] != second_me["user"]["id"]
    assert subjects[0] != subjects[1]


def test_local_auth_still_works_when_supabase_is_configured(client, monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    _install_supabase(monkeypatch, private_key, {})
    register = client.post(
        "/api/auth/register",
        json={"email": "local@example.com", "password": "correct-horse", "display_name": "Local"},
    )
    assert register.status_code == 200
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {register.json()['token']}"})
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "local@example.com"
