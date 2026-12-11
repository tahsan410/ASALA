"""Session tokens.

The raw token is shown to the staff member once and never stored. Only its
SHA-256 hash goes into `auth_sessions.refresh_token_hash`, so a leaked database
row cannot be used to log in (docs/MVP_SCOPE.md 5).
"""
import hashlib
import hmac
import secrets

TOKEN_BYTES = 32


def new_session_token() -> str:
    """A fresh, unguessable bearer token. Cryptographically random, URL-safe."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> str:
    """The value stored in the database: the SHA-256 hex digest of the token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(left: str, right: str) -> bool:
    """Compare two strings without leaking their contents through timing."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
