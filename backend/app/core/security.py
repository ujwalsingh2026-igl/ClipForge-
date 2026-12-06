"""Security utilities: Argon2id passwords, JWT tokens, AES-256-GCM encryption, SSRF validation."""

import base64
import hashlib
import ipaddress
import os
import secrets
import socket
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

_password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)

COMMON_BREACHED_PASSWORDS = frozenset(
    {
        "password1234",
        "123456789012",
        "qwertyuiop12",
        "letmein12345",
        "admin1234567",
        "clipforge123",
    }
)


def hash_password(password: str) -> str:
    """Hash a password with Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def is_password_breached(password: str) -> bool:
    """Basic check against common breached passwords."""
    return password.lower() in COMMON_BREACHED_PASSWORDS


def hash_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of a refresh or verification token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    *,
    user_id: str,
    org_id: str,
    role: str,
    actor_type: str = "human",
    expires_delta: timedelta | None = None,
) -> str:
    """Mint a signed JWT access token explicitly carrying actor_type."""
    settings = get_settings()
    now = datetime.now(UTC)
    exp = now + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))
    payload: dict[str, Any] = {
        "sub": user_id,
        "org_id": org_id,
        "role": role,
        "actor_type": actor_type,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": secrets.token_hex(12),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and verify a JWT access token."""
    settings = get_settings()
    return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])


def _get_aes_key() -> bytes:
    """Derive 32-byte AES-256 key from config or deterministic dev fallback."""
    settings = get_settings()
    if settings.token_encryption_key:
        raw = base64.b64decode(settings.token_encryption_key)
        if len(raw) == 32:
            return raw
    return hashlib.sha256(settings.jwt_secret_key.encode("utf-8")).digest()


def encrypt_secret(plaintext: str) -> bytes:
    """Encrypt sensitive social OAuth token with AES-256-GCM."""
    aes = AESGCM(_get_aes_key())
    nonce = os.urandom(12)
    ciphertext = aes.encrypt(nonce, plaintext.encode("utf-8"), None)
    return nonce + ciphertext


def decrypt_secret(blob: bytes) -> str:
    """Decrypt AES-256-GCM encrypted token."""
    aes = AESGCM(_get_aes_key())
    nonce, ciphertext = blob[:12], blob[12:]
    return aes.decrypt(nonce, ciphertext, None).decode("utf-8")


def validate_safe_import_url(url: str) -> str:
    """Validate an HTTPS URL against SSRF (blocks loopback, private, link-local, metadata IPs)."""
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Only public HTTPS URLs are permitted.")

    hostname = parsed.hostname.lower()
    if hostname in {"localhost", "metadata.google.internal"}:
        raise ValueError("Host is blocked by SSRF policy.")

    try:
        infos = socket.getaddrinfo(hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"DNS resolution failed for host: {hostname}") from exc

    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"Resolved IP {ip_str} is disallowed by SSRF guard.")

    return url.strip()
