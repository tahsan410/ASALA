"""Time-based one-time passwords (the authenticator-app second factor).

The secret is generated once, encrypted at rest, and shown to the operator only
in the `otpauth://` provisioning URI printed by the bootstrap command. It is
never written to a log or to an audit row.
"""
import pyotp

from app.config import get_settings

# One step before and after the current 30-second window, to tolerate clock drift.
VALID_WINDOW = 1


def generate_secret() -> str:
    """A new base32 TOTP secret (160 bits of entropy)."""
    return pyotp.random_base32()


def provisioning_uri(secret: str, email: str) -> str:
    """The `otpauth://` URI an authenticator app scans.

    It contains the secret, so it is only ever printed to the operator's own
    terminal. Never log it and never store it.
    """
    issuer = get_settings().admin_totp_issuer
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer)


def verify_code(secret: str, code: str) -> bool:
    """True when the code is valid for this secret. Never raises on a wrong code."""
    if not code:
        return False
    return bool(pyotp.TOTP(secret).verify(code.strip(), valid_window=VALID_WINDOW))
