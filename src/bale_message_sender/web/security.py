"""Password hashing and at-rest encryption for the stored Bale API key."""

from __future__ import annotations

import base64
import hashlib

import bcrypt
from cryptography.fernet import Fernet, InvalidToken


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


def _fernet(encryption_key: str) -> Fernet:
    """Derive a valid Fernet key from an arbitrary-length secret.

    Lets BALE_ENCRYPTION_KEY be any random string rather than requiring the
    operator to generate a base64 urlsafe 32-byte key by hand.
    """
    digest = hashlib.sha256(encryption_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plain: str, encryption_key: str) -> str:
    return _fernet(encryption_key).encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str, encryption_key: str) -> str:
    try:
        return _fernet(encryption_key).decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError(
            "stored secret cannot be decrypted with the current encryption key"
        ) from exc
