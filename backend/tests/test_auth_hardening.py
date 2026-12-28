import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm

from app import db as db_module
from app.config import Settings, get_settings
from app.main import app
from app.models import Profile, User
from app.security import create_access_token
from app.supabase_jwt import reset_jwks_client


@pytest.fixture()
def supabase(monkeypatch):
    """A local stand-in for the Supabase Auth HTTP API. JWT checks use the real JWKS client."""
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk.update({"kid": "k1", "alg": "ES256", "use": "sig"})
    users: dict[str, dict] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/auth/v1/.well-known/jwks.json":
                return self._send(200, {"keys": [jwk]})
            if self.path == "/auth/v1/user":
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                subject = jwt.decode(token, options={"verify_signature": False})["sub"]
                if subject in users and self.headers.get("apikey") == "sb_publishable_test":
                    return self._send(200, users[subject])
                return self._send(401, {"msg": "invalid"})
            self._send(404, {})

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("SUPABASE_URL", url)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test")
    monkeypatch.setenv("NEXUS_ALLOW_LOCAL_AUTH", "")
    get_settings.cache_clear()
    reset_jwks_client()

    class Fake:
        def user(self, email, confirmed=True, **metadata):
            subject = str(uuid4())
            users[subject] = {
                "id": subject,
                "email": email,
                "email_confirmed_at": "2026-12-27T12:00:00Z" if confirmed else None,
                "user_metadata": metadata,
            }
            return subject

        def token(self, subject, signing_key=None, kid="k1", **overrides):
            now = datetime.now(timezone.utc)
            claims = {
                "sub": subject, "aud": "authenticated", "iss": f"{url}/auth/v1", "role": "authenticated",
                "iat": int(now.timestamp()), "exp": int((now + timedelta(minutes=10)).timestamp()),
            }
            claims.update(overrides)
            claims = {k: v for k, v in claims.items() if v is not None}
            return jwt.encode(claims, signing_key or key, algorithm="ES256", headers={"kid": kid})

        def headers(self, subject, **overrides):
            return {"Authorization": f"Bearer {self.token(subject, **overrides)}"}

    fake = Fake()
    fake.users = users
    yield fake
    server.shutdown()
    reset_jwks_client()
    get_settings.cache_clear()


def test_registration_display_name_is_provisioned_and_profile_persists(client, supabase):
    subject = supabase.user("grace@example.com", display_name="Grace Hopper")
    headers = supabase.headers(subject)
    me = client.get("/api/auth/me", headers=headers).json()
    assert me["user"]["id"] == subject
    assert me["user"]["displayName"] == "Grace Hopper"
    assert me["workspaces"][0]["name"] == "Grace Hopper's workspace"

    saved = client.patch("/api/auth/profile", headers=headers, json={"display_name": "Admiral Hopper"})
    assert saved.status_code == 200, saved.text
    assert client.get("/api/auth/me", headers=headers).json()["user"]["displayName"] == "Admiral Hopper"
    assert client.patch("/api/auth/profile", headers=headers, json={"display_name": "   "}).status_code == 422

    if db_module.engine.dialect.name == "postgresql":
        db = db_module.SessionLocal()
        try:
            assert db.get(Profile, UUID(subject)).display_name == "Admiral Hopper"
        finally:
            db.close()


def test_display_name_falls_back_only_when_missing(client, supabase):
    subject = supabase.user("plain@example.com", display_name={"role": "owner"})
    me = client.get("/api/auth/me", headers=supabase.headers(subject)).json()
    assert me["user"]["displayName"] == "plain"


def test_invalid_tokens_are_rejected_with_real_jwks(client, supabase):
    subject = supabase.user("valid@example.com")
    assert client.get("/api/auth/me", headers=supabase.headers(subject)).status_code == 200
    past = int((datetime.now(timezone.utc) - timedelta(minutes=1)).timestamp())
    other = ec.generate_private_key(ec.SECP256R1())
    cases = [
        supabase.token(subject, exp=past),
        supabase.token(subject, exp=None),
        supabase.token(subject, iss="https://evil.example/auth/v1"),
        supabase.token(subject, aud="anon"),
        supabase.token(subject, role="service_role"),
        supabase.token(subject, role="anon"),
        supabase.token(subject, is_anonymous=True),
        supabase.token("not-a-uuid"),
        supabase.token(subject, signing_key=other),
        supabase.token(subject, kid="unknown"),
        jwt.encode({"sub": subject, "aud": "authenticated"}, "secret", algorithm="HS256"),
        jwt.encode({"sub": subject}, None, algorithm="none"),
        "garbage",
    ]
    for token in cases:
        response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401, response.text


def test_unverified_banned_and_revoked_accounts_are_rejected(client, supabase):
    pending = supabase.user("pending@example.com", confirmed=False)
    supabase.users[pending]["confirmed_at"] = "2026-12-27T12:00:00Z"
    supabase.users[pending]["user_metadata"] = {"email_verified": True}
    assert client.get("/api/auth/me", headers=supabase.headers(pending)).status_code == 403

    banned = supabase.user("banned@example.com")
    supabase.users[banned]["banned_until"] = "2999-01-01T00:00:00Z"
    assert client.get("/api/auth/me", headers=supabase.headers(banned)).status_code == 401

    revoked = supabase.user("revoked@example.com")
    headers = supabase.headers(revoked)
    del supabase.users[revoked]
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_two_supabase_users_cannot_reach_each_other(client, supabase):
    first = supabase.headers(supabase.user("one@example.com"))
    second = supabase.headers(supabase.user("two@example.com"))
    ws_one = client.get("/api/auth/me", headers=first).json()["workspaces"][0]["id"]
    ws_two = client.get("/api/auth/me", headers=second).json()["workspaces"][0]["id"]
    credential = client.post(
        f"/api/workspaces/{ws_one}/credentials", headers=first,
        json={"name": "c", "integration_key": "telegram", "auth_type": "bot_token", "payload": {"bot_token": "s3cret"}},
    ).json()
    assert client.get(f"/api/workspaces/{ws_one}/credentials", headers=second).status_code == 404
    assert client.get(f"/api/workspaces/{ws_two}/credentials/{credential['id']}", headers=second).status_code == 404
    assert client.get(f"/api/workspaces/{ws_two}/credentials", headers=second).json() == []


def test_existing_local_account_is_not_taken_over_by_email(client, supabase):
    db = db_module.SessionLocal()
    try:
        db.add(User(email="shared@example.com", password_hash="x", display_name="Local"))
        db.commit()
    finally:
        db.close()
    subject = supabase.user("shared@example.com")
    assert client.get("/api/auth/me", headers=supabase.headers(subject)).status_code == 409


def test_local_auth_is_off_by_default_when_supabase_is_configured(client, supabase):
    body = {"email": "local@example.com", "password": "correct-horse", "display_name": "Local"}
    assert client.post("/api/auth/register", json=body).status_code == 403
    assert client.post("/api/auth/login", json=body).status_code == 403
    token = create_access_token(uuid4(), "local@example.com")
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/api/health").json()["auth"] == {"local": False, "supabase": True}


def _settings(**values):
    base = {
        "nexus_env": "production",
        "supabase_url": "https://project.supabase.co",
        "supabase_publishable_key": "sb_publishable_abc",
        "supabase_jwks_url": "",
        "supabase_jwt_issuer": "",
        "supabase_jwt_audience": "authenticated",
        "nexus_allow_local_auth": None,
    }
    base.update(values)
    return Settings(_env_file=None, **base)


def test_production_auth_configuration_fails_closed():
    good = _settings()
    assert good.auth_config_errors() == []
    assert good.local_auth_enabled is False

    service_role = jwt.encode({"role": "service_role"}, "secret", algorithm="HS256")
    invalid = [
        {"supabase_url": "", "supabase_publishable_key": ""},
        {"supabase_publishable_key": ""},
        {"supabase_publishable_key": "sb_secret_abc"},
        {"supabase_publishable_key": service_role},
        {"supabase_url": "http://project.supabase.co"},
        {"supabase_url": "http://127.0.0.1:9999"},
        {"supabase_jwt_issuer": "https://other.supabase.co/auth/v1"},
        {"supabase_jwks_url": "https://other.example/jwks.json"},
        {"supabase_jwt_audience": "anon"},
        {"nexus_allow_local_auth": True},
        {"nexus_env": "prod"},
    ]
    for values in invalid:
        settings = _settings(**values)
        assert settings.auth_config_errors(), values
        assert settings.local_auth_enabled is False, values

    assert _settings(nexus_env="development", supabase_url="", supabase_publishable_key="", nexus_allow_local_auth=True).local_auth_enabled is True
    assert _settings(nexus_env="development").local_auth_enabled is False
    assert _settings(nexus_env="development", supabase_url="", supabase_publishable_key="", nexus_allow_local_auth=False).auth_config_errors()


def test_production_disables_local_auth_at_runtime(auth_client, monkeypatch):
    monkeypatch.setenv("NEXUS_ENV", "production")
    monkeypatch.setenv("NEXUS_ALLOW_LOCAL_AUTH", "")
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_abc")
    get_settings.cache_clear()
    try:
        assert auth_client.get("/api/auth/me").status_code == 401
        assert auth_client.get(f"/api/workspaces/{auth_client.workspace_id}/workflows").status_code == 401
        body = {"email": "owner@example.com", "password": "correct-horse", "display_name": "Owner"}
        assert auth_client.post("/api/auth/login", json=body).status_code == 403
        assert auth_client.post("/api/auth/register", json=body).status_code == 403

        monkeypatch.setenv("SUPABASE_URL", "")
        monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "")
        get_settings.cache_clear()
        assert auth_client.get("/api/auth/me").status_code == 503
        assert auth_client.post("/api/auth/login", json=body).status_code == 503
        with pytest.raises(RuntimeError, match="SUPABASE_URL is required in production"):
            with TestClient(app):
                pass
    finally:
        get_settings.cache_clear()


def test_fully_unset_auth_configuration_fails_closed(client, monkeypatch):
    for name in (
        "NEXUS_ENV", "NEXUS_ALLOW_LOCAL_AUTH", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_JWKS_URL", "SUPABASE_JWT_ISSUER", "SUPABASE_JWT_AUDIENCE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.nexus_allow_local_auth is None
        assert settings.supabase_enabled is False
        assert settings.local_auth_enabled is False
        assert any("No authentication method is enabled" in error for error in settings.auth_config_errors())

        body = {"email": "unset@example.com", "password": "correct-horse", "display_name": "Unset"}
        assert client.post("/api/auth/register", json=body).status_code == 503
        assert client.post("/api/auth/login", json=body).status_code == 503
        token = create_access_token(uuid4(), "unset@example.com")
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 503
        assert client.get("/api/health").json()["auth"] == {"local": False, "supabase": False}
        with pytest.raises(RuntimeError, match="No authentication method is enabled"):
            with TestClient(app):
                pass

        monkeypatch.setenv("NEXUS_ALLOW_LOCAL_AUTH", "true")
        get_settings.cache_clear()
        assert get_settings().auth_config_errors() == []
        assert client.post("/api/auth/register", json=body).status_code == 200
    finally:
        get_settings.cache_clear()
