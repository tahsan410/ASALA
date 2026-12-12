"""Encryption of the TOTP secret at rest.

`staff_mfa_credentials.totp_secret_encrypted` is a bytea column
(docs/DB_SCHEMA.md 3): the shared secret of the authenticator app is encrypted
with a server-side key before it is written.

The plain secret never leaves this module except through `decrypt_secret`. No
exception message ever contains the secret or the key.
"""
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class EncryptionNotConfigured(RuntimeError):
    """The server-side encryption key is missing, so nothing can be encrypted."""


class DecryptionFailed(RuntimeError):
    """The stored value could not be decrypted with the configured key."""


def _fernet() -> Fernet:
    key = get_settings().admin_totp_secret_key
    if key is None:
        raise EncryptionNotConfigured(
            "ASALA_ADMIN_TOTP_SECRET_KEY is not set. The TOTP secret cannot be encrypted."
        )
    raw = key.get_secret_value() if hasattr(key, "get_secret_value") else str(key)
    raw = raw.strip().encode("utf-8")
    try:
        return Fernet(raw)
    except (ValueError, TypeError) as exc:
        raise EncryptionNotConfigured(
            "ASALA_ADMIN_TOTP_SECRET_KEY is not a valid Fernet key. The TOTP secret cannot be encrypted."
        ) from exc


def encrypt_secret(plain_text: str) -> bytes:
    """Encrypt a secret for storage. Returns the bytes to put in the bytea column."""
    return _fernet().encrypt(plain_text.encode("utf-8"))


def decrypt_secret(cipher_text: bytes) -> str:
    """Decrypt a stored secret. Raises DecryptionFailed without echoing anything."""
    try:
        return _fernet().decrypt(bytes(cipher_text)).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as exc:
        raise DecryptionFailed(
            "The stored TOTP secret could not be decrypted with the configured key."
        ) from exc
