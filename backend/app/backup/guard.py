"""Which database a backup may read.

This module is the safety gate for every backup run. It exists because a
backup reads a **production** database, and a backup that is pointed at the
wrong database is a data exfiltration event: the artifact would contain one
customer's data under another customer's backup name.

The rules here fail closed. Every check happens BEFORE a connection is
opened, and the connected database's identity is checked again before a
single byte is dumped.

**The actual security boundary is a pair, and it is important not to
mistake the third check for one of them.** The boundary is:

1. **The allow-lists** - the operator's explicit, per-host, per-database
   decision. An empty allow-list refuses everything.
2. **The connected identity check** - `verify_connected_database`, which
   confirms the live `current_database()` is the database that was
   configured.

A backup or restore may only proceed when **both** hold. The allow-lists
are the *operator intent* control; the identity check is the *technical*
control.

**The pooled-host name check is a third, redundant layer.** It is a
heuristic on a *name*: it refuses a host whose name contains "pooler". It
is defence in depth and a convenient early refusal for one common naming
convention. It is **not** the control, and nothing here should be read as
saying it is. A host called `pgbouncer.internal` that is not on the
allow-list is refused by the allow-list, not by the name check; and a host
called `pgbouncer.internal` that *is* on the allow-list was admitted by a
deliberate operator decision. The function is named
`_looks_like_a_pooled_host_name` for exactly this reason, so that nobody
later "simplifies" it into a real control or removes it believing it is
load-bearing.

**The one real limitation, stated plainly.** For an allow-listed host, the
identity check is the only remaining guarantee, and on a transaction-pooling
proxy `current_database()` returns the name of whatever database the pooled
backend happens to be serving - which may match the expected name and still
not prove which database the dump came from. The name check cannot fix this
either; it only happens to catch two of the possible names. There is no
reliable, portable way for a client to ask libpq "am I behind a pooler?" -
PgBouncer does not advertise itself, and `SHOW POOLS` needs pooler
credentials - so no technical pooler detection is attempted here, because a
half-working detection would be a false sense of assurance.

**This gate is deliberately separate from `migrations/guard.py`.** The
migration gate exists because Alembic reached production by mistake
(`docs/INCIDENT_0004_RBAC_PRODUCTION.md`). A backup is a different code
path with a different risk, and reusing the migration gate would mean
weakening or complicating a guard that is already in place. The migration
guard is NOT modified by this module, and this module does not import it.

The rules, in the order they are applied:

* **The URL comes from its own variable.** `ASALA_BACKUP_DATABASE_URL` only.
  `ASALA_DATABASE_URL` is never read as a fallback, because the application
  URL is exactly the one that points at production.
* **The database must be named exactly** in `ASALA_BACKUP_ALLOWED_DATABASE`.
* **The host must be on an explicit local allow-list**
  (`ASALA_BACKUP_ALLOWED_HOSTS`). An empty allow-list refuses everything.
* **A host whose NAME looks pooled is refused early.** This is a
  defence-in-depth pre-filter on the name, not the control. See above.
* **Neon, Render and any other remote host is always refused.** A backup in
  this phase is LOCAL-ONLY by definition; a remote target is a production
  operation that has not been approved.
* **The live `current_database()` must equal the expected name** before the
  dump starts.

**This gate also guards RESTORE targets.** A restore *writes* to its target,
so it is at least as dangerous as a backup source: restoring into the wrong
database destroys the wrong database. `pipeline.restore_backup` therefore
calls the same `resolve_backup_target` and the same
`verify_connected_database` before it opens a write path, so an unlisted,
remote or pooled restore target is refused exactly like an unlisted backup
source. The allow-lists are separate settings
(`ASALA_BACKUP_RESTORE_ALLOWED_DATABASE` / `_HOSTS`), because a restore
target is normally a different, disposable database from the source; when
they are unset the backup allow-lists are used.

No message in this module ever contains a URL, a password or a secret. Only
the host and the database name are ever named, and only when refusing, so the
operator can see which target was rejected.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy.engine import URL

#: Hostnames that are never a legal backup target, whatever the allow-list
#: says. This is a belt-and-braces list on top of the allow-list, so that a
#: mistyped allow-list cannot open a remote database.
FORBIDDEN_HOST_SUFFIXES = (
    ".neon.tech",
    ".neon.build",
    ".onrender.com",
    ".render.com",
    ".amazonaws.com",
    ".azure.com",
    ".database.windows.net",
)

#: A database name that may be named at all.
DATABASE_NAME_PATTERN = re.compile(r"^[a-z0-9_]{3,63}$")


class BackupTargetRefused(RuntimeError):
    """The backup target cannot be proven safe to read.

    Raised before a connection is opened, and again when the connected
    database turns out not to be the one that was configured.
    """


@dataclass(frozen=True)
class BackupTarget:
    """A backup target that passed every check.

    `is_local` is always True here. There is no production backup target in
    this phase: producing one would need a separate, explicit, owner-approved
    change.
    """

    url: URL
    database: str
    host: str
    is_local: bool = True


def _looks_like_a_pooled_host_name(host: str) -> bool:
    """True when the host's NAME follows a common pooled-host convention.

    This is a **name check, not a connection check** and not a security
    control. It refuses the common naming convention early, before any
    connection is attempted, so that an operator who casually points the
    tool at a production pooler is stopped by a clear message.

    It cannot detect a pooler whose name does not contain "pooler", and it
    does not need to: the allow-list and `verify_connected_database` are
    the controls. The name is deliberately spelled out in the function name
    so that the distinction survives.
    """
    lowered = host.lower()
    return "-pooler" in lowered or "pooler" in lowered


def _is_forbidden_remote(host: str) -> bool:
    lowered = host.lower()
    return any(lowered.endswith(suffix) for suffix in FORBIDDEN_HOST_SUFFIXES)


def _allowed_names(raw: str) -> set[str]:
    """The database names on the allow-list, lowercased."""
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def _allowed_hosts(raw: str) -> set[str]:
    """The hosts on the allow-list, lowercased."""
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def describe_target(url: URL) -> str:
    """A one-line description of the target. Never shows the password."""
    return f"host: {url.host}, database: {url.database}"


def resolve_backup_target(
    *,
    url: URL,
    allowed_databases: str,
    allowed_hosts: str,
) -> BackupTarget:
    """Check the target against every rule. Raises before anything connects.

    The order is deliberate: the cheapest and most decisive checks come
    first, so a pooled or remote production connection is refused before
    anybody starts thinking about allow-lists.
    """
    host = (url.host or "").strip()
    database = (url.database or "").strip()

    if not host:
        raise BackupTargetRefused("Refused: the backup target has no host.")
    if not database:
        raise BackupTargetRefused("Refused: the backup target has no database name.")

    # This is the defence-in-depth NAME pre-filter, not the control. The
    # controls are the allow-lists below and `verify_connected_database`
    # after the connection. It stays here because a cheap, decisive early
    # refusal for the obvious mistake is worth having.
    if _looks_like_a_pooled_host_name(host):
        raise BackupTargetRefused(
            f"Refused: the target host '{host}' looks like a pooled host. A pooled "
            "session is not bound to one database, so the backup cannot prove which "
            "database it read. This is a check on the host's name, not proof that the "
            "target is a pooler."
        )

    if _is_forbidden_remote(host):
        raise BackupTargetRefused(
            f"Refused: the target host '{host}' is a remote database host. A backup in this "
            "phase is LOCAL-ONLY. Production backups need a separate, explicit approval."
        )

    if not DATABASE_NAME_PATTERN.match(database.lower()):
        raise BackupTargetRefused("Refused: the target database name is not usable.")

    allowed_db = _allowed_names(allowed_databases)
    if not allowed_db:
        raise BackupTargetRefused(
            "Refused: ASALA_BACKUP_ALLOWED_DATABASE is not set. "
            "List the exact name of the database this backup may read."
        )
    if database.lower() not in allowed_db:
        raise BackupTargetRefused(
            f"Refused: the target database '{database}' is not listed in "
            "ASALA_BACKUP_ALLOWED_DATABASE."
        )

    allowed_host = _allowed_hosts(allowed_hosts)
    if not allowed_host:
        raise BackupTargetRefused(
            "Refused: ASALA_BACKUP_ALLOWED_HOSTS is not set. "
            "List the exact local hosts this backup may read."
        )
    if host.lower() not in allowed_host:
        raise BackupTargetRefused(
            f"Refused: the target host '{host}' is not listed in ASALA_BACKUP_ALLOWED_HOSTS. "
            "Only the explicitly allowed local hosts may be read."
        )

    return BackupTarget(url=url, database=database, host=host, is_local=True)


def verify_connected_database(connection, expected_database: str) -> None:
    """Confirm the connected database is the one that was configured.

    This runs after the connection is open but before the dump starts, so a
    URL that silently points at a different database is caught before any
    data is read out of it.
    """
    from sqlalchemy import text

    row = connection.execute(
        text("SELECT current_database() AS db, current_user AS usr")
    ).one()
    live_database = (row[0] or "").strip()
    if live_database.lower() != expected_database.strip().lower():
        raise BackupTargetRefused(
            f"Refused: the connected database '{live_database}' is not the configured database "
            f"'{expected_database}'. The target cannot be verified."
        )
