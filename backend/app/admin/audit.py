"""Writing to `audit_logs`.

`audit_logs` is append-only (a database trigger refuses UPDATE and DELETE), so
every admin action is a new row. The `before` and `after` payloads hold only
public data: never a password, a hash, a session token, a TOTP secret or a
signed URL (docs/MVP_SCOPE.md 5).

`audit_logs.entity_id` has no foreign key, so it can also point at a row that
has already been deleted - that is how a failed Cloudinary delete is recorded.
"""
import ipaddress
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.audit import AuditLog

# Keys that must never reach an audit row.
_FORBIDDEN_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "refresh_token",
        "refresh_token_hash",
        "secret",
        "totp_secret",
        "totp_secret_encrypted",
        "api_key",
        "api_secret",
        "authorization",
    }
)


def sanitize(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Drop any key whose name looks like a secret. The values are never inspected."""
    if payload is None:
        return None
    return {key: value for key, value in payload.items() if key.lower() not in _FORBIDDEN_KEYS}


def safe_ip(ip: str | None) -> str | None:
    """Only a real IP address is stored: `audit_logs.ip` is an inet column."""
    if not ip:
        return None
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None


def write_audit_log(
    session: Session,
    *,
    action: str,
    entity_type: str,
    actor_staff_id: uuid.UUID | None = None,
    actor_type: str = "staff",
    entity_id: uuid.UUID | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    request_id: str | None = None,
    ip: str | None = None,
) -> AuditLog:
    """Append one audit row. The caller commits it in the same transaction as the change."""
    row = AuditLog(
        actor_type=actor_type,
        actor_staff_id=actor_staff_id,
        actor_customer_id=None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=sanitize(before),
        after=sanitize(after),
        request_id=request_id,
        ip=safe_ip(ip),
    )
    session.add(row)
    return row
