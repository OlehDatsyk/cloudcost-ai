"""Encryption at rest for cloud provider credentials (Fernet: AES-128-CBC + HMAC-SHA256).

The key is SECRETS_ENCRYPTION_KEY (any string; a Fernet key is derived from it with HKDF). Production refuses to
start without it; development falls back to a key derived from JWT_SECRET_KEY. To rotate, set
SECRETS_ENCRYPTION_KEY="new,old": new values are encrypted with the first key and existing values remain readable
with the others. If no configured key can decrypt a stored value, the credentials must be entered again (the API
reports the account as "needs re-entry"); they are never returned to the browser in any case.
"""

from __future__ import annotations

import base64
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import get_settings

PREFIX = "enc:v1:"


@lru_cache(maxsize=4)
def _fernet(material: str) -> Fernet:
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"cloudcost-secrets", info=b"secrets").derive(
        material.encode("utf-8")
    )
    return Fernet(base64.urlsafe_b64encode(key))


def _keys() -> list[str]:
    s = get_settings()
    keys = [k.strip() for k in (s.secrets_encryption_key or "").split(",") if k.strip()]
    return keys or [s.jwt_secret_key]


def _current() -> Fernet:
    return _fernet(_keys()[0])


def _any() -> MultiFernet:
    return MultiFernet([_fernet(k) for k in _keys()])


def encrypt(value: str) -> str:
    return PREFIX + _current().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str | None:
    """Returns None when the value cannot be decrypted (key changed or data corrupted)."""
    if not token.startswith(PREFIX):
        return None
    try:
        return _any().decrypt(token[len(PREFIX) :].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
