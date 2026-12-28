import hashlib
import hmac
import ipaddress
import json
import re
import socket
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

password_hasher = PasswordHasher()

SECRET_KEYS = {
    "password",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "apikey",
    "secret",
    "authorization",
    "client_secret",
    "bot_token",
    "private_key",
}

REDACT_PATTERN = re.compile(
    r"(bearer\s+)[a-z0-9\-\._~\+\/]+=*",
    re.IGNORECASE,
)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password_hash or password_hash.startswith("!"):
        return False
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _fernet() -> Fernet:
    settings = get_settings()
    key = settings.nexus_encryption_key.strip()
    if not key:
        # Deterministic development fallback derived from the secret key.
        # Production boot refuses an empty encryption key.
        digest = hashlib.sha256(settings.nexus_secret_key.encode()).digest()
        import base64

        key = base64.urlsafe_b64encode(digest).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_payload(payload: dict[str, Any]) -> bytes:
    return _fernet().encrypt(json.dumps(payload).encode())


def decrypt_payload(token: bytes) -> dict[str, Any]:
    try:
        raw = _fernet().decrypt(token)
    except InvalidToken as exc:
        raise ValueError("Credential payload could not be decrypted") from exc
    return json.loads(raw.decode())


def create_access_token(user_id: UUID, email: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.nexus_secret_key, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    return jwt.decode(token, settings.nexus_secret_key, algorithms=["HS256"], options={"require": ["exp", "sub"]})


def hash_secret(value: str) -> str:
    settings = get_settings()
    return hmac.new(settings.nexus_secret_key.encode(), value.encode(), hashlib.sha256).hexdigest()


def verify_hmac(secret: str, body: bytes, signature: str) -> bool:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    provided = signature.removeprefix("sha256=")
    # compare_digest raises TypeError for non-ASCII text, so compare bytes.
    return hmac.compare_digest(digest.encode(), provided.encode("utf-8", "surrogatepass"))


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if str(key).lower() in SECRET_KEYS or str(key).lower().endswith("_token"):
                cleaned[key] = "[redacted]"
            else:
                cleaned[key] = redact(item)
        return cleaned
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return REDACT_PATTERN.sub(r"\1[redacted]", value)
    return value


BLOCKED_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]


class SSRFError(ValueError):
    pass


def _is_blocked_ip(ip: str) -> bool:
    address = ipaddress.ip_address(ip)
    if address.is_private or address.is_loopback or address.is_link_local or address.is_multicast:
        return True
    if address.is_reserved or address.is_unspecified:
        return True
    return any(address in network for network in BLOCKED_NETWORKS)


def assert_safe_url(url: str, allow_mock: bool = False) -> None:
    settings = get_settings()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise SSRFError("Only http and https URLs are allowed")
    if parsed.username or parsed.password:
        raise SSRFError("URLs must not include credentials")
    host = parsed.hostname
    if not host:
        raise SSRFError("URL host is required")
    if allow_mock and settings.nexus_allow_mock_integrations:
        mock_host = urlparse(settings.nexus_mock_integration_url).hostname
        if host in {mock_host, "127.0.0.1", "localhost"} and parsed.port in {8099, None, 80}:
            return
        if settings.nexus_mock_integration_url.rstrip("/") in url.rstrip("/"):
            return
    if host in {"localhost", "metadata.google.internal"}:
        raise SSRFError("Host is not allowed")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise SSRFError("Host could not be resolved") from exc
    for info in infos:
        ip = info[4][0]
        if _is_blocked_ip(ip):
            raise SSRFError("Resolved address is not allowed")
