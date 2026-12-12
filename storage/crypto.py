"""
Fernet (AES-128-CBC + HMAC-SHA256) Encryption-at-Rest Helper for Meta Graph API Tokens.

Security behavior:
  - Reads `TOKEN_ENCRYPTION_KEY` from environment (Render/Railway secret store).
  - Accepts either a standard 44-char Fernet key OR any strong passphrase (deterministically
    derived via SHA-256 -> URL-safe base64 32-byte key so deployment never crashes on key format).
  - Prefixes ciphertext with `enc:v1:` so legacy plaintext rows in local SQLite read seamlessly
    and automatically upgrade to encrypted storage on next write.
  - When `TOKEN_ENCRYPTION_KEY` is unset (local development), operates as a safe passthrough.
"""
import base64
import hashlib
import logging
import os
from typing import Optional

logger = logging.getLogger("OctopusCrypto")

ENC_PREFIX = "enc:v1:"


def _get_fernet(explicit_key: Optional[str] = None):
    raw_key = (explicit_key if explicit_key is not None else os.getenv("TOKEN_ENCRYPTION_KEY", "")).strip()
    if not raw_key:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        logger.warning("cryptography package not installed — token encryption disabled.")
        return None
    try:
        # Check if caller supplied a valid native Fernet key first
        return Fernet(raw_key.encode("utf-8"))
    except Exception:
        # Derive a deterministic 32-byte Fernet key from any passphrase
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        derived = base64.urlsafe_b64encode(digest)
        return Fernet(derived)


def is_encryption_enabled(explicit_key: Optional[str] = None) -> bool:
    return _get_fernet(explicit_key) is not None


def encrypt_secret(plaintext: Optional[str], explicit_key: Optional[str] = None) -> str:
    """Encrypts a secret string for DB storage; idempotent if already `enc:v1:`-prefixed."""
    val = str(plaintext or "").strip()
    if not val:
        return ""
    if val.startswith(ENC_PREFIX):
        return val
    f = _get_fernet(explicit_key)
    if f is None:
        return val
    token = f.encrypt(val.encode("utf-8")).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_secret(stored: Optional[str], explicit_key: Optional[str] = None) -> str:
    """Decrypts an `enc:v1:` secret from DB storage; passes legacy plaintext through safely."""
    val = str(stored or "").strip()
    if not val:
        return ""
    if not val.startswith(ENC_PREFIX):
        return val
    f = _get_fernet(explicit_key)
    if f is None:
        logger.error("Encrypted token found in DB but TOKEN_ENCRYPTION_KEY is not set!")
        return ""
    try:
        raw_ct = val[len(ENC_PREFIX):].encode("ascii")
        return f.decrypt(raw_ct).decode("utf-8")
    except Exception as exc:
        logger.error(f"Failed to decrypt stored secret (wrong TOKEN_ENCRYPTION_KEY?): {exc}")
        return ""
