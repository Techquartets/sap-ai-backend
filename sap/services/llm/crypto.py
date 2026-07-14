"""Symmetric encryption helpers for secrets stored at rest (e.g. BYOL API keys).

Encryption uses Fernet (AES-128-CBC + HMAC) from the ``cryptography`` package.

The Fernet key is resolved from, in order of precedence:
    1. ``LLM_ENCRYPTION_KEY`` environment variable (a urlsafe base64 32-byte key).
    2. A key deterministically derived from Django's ``SECRET_KEY``.

For production, set ``LLM_ENCRYPTION_KEY`` to a stable, secret value generated via
``Fernet.generate_key()``. If it changes, previously encrypted values become
unreadable.
"""

import base64
import hashlib
import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

_ENC_PREFIX = "fernet:"


def _derive_key_from_secret(secret: str) -> bytes:
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


@lru_cache(maxsize=1)
def _get_fernet() -> Fernet:
    key = (os.getenv("LLM_ENCRYPTION_KEY") or "").strip()
    if key:
        return Fernet(key.encode("utf-8"))

    from django.conf import settings

    return Fernet(_derive_key_from_secret(settings.SECRET_KEY))


def is_encrypted(value: str) -> bool:
    return isinstance(value, str) and value.startswith(_ENC_PREFIX)


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a plaintext secret. Empty input returns an empty string."""
    if not plaintext:
        return ""
    token = _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")
    return f"{_ENC_PREFIX}{token}"


def decrypt_secret(stored: str) -> str:
    """Decrypt a stored secret.

    Transparently handles legacy plaintext values (those without the encryption
    prefix) so existing rows keep working before they are re-saved.
    """
    if not stored:
        return ""
    if not is_encrypted(stored):
        # Legacy / unencrypted value stored before encryption was enabled.
        return stored
    token = stored[len(_ENC_PREFIX):]
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        raise ValueError(
            "Failed to decrypt stored secret. The encryption key may have changed."
        )
