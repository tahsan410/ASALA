"""Argon2id password hashing.

The password never leaves this module in plain text: only the hash is stored, and
`verify_password` compares in constant time so a wrong password cannot be found
by timing.
"""
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

# A deliberate, slow default: 64 MiB and 3 passes. Tuned for a free-tier server,
# not for maximum work factor.
_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)

MIN_PASSWORD_LENGTH = 12


class PasswordTooShort(ValueError):
    """The password does not meet the minimum length."""


def check_password_policy(password: str) -> None:
    """Raise PasswordTooShort when the password is too short to be accepted."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordTooShort(f"The password must be at least {MIN_PASSWORD_LENGTH} characters long.")


def hash_password(password: str) -> str:
    """Hash a password with Argon2id. The plain text is not stored anywhere."""
    check_password_policy(password)
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """True when the password matches the stored hash. Never raises on a wrong password."""
    if not stored_hash:
        return False
    try:
        _hasher.verify(stored_hash, password)
    except (VerifyMismatchError, InvalidHashError, ValueError):
        return False
    return True


def needs_rehash(stored_hash: str) -> bool:
    """True when the stored hash was made with older parameters."""
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except (InvalidHashError, ValueError):
        return False
