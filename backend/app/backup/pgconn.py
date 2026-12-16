"""How a connection reaches libpq without a secret in the argument vector.

**The problem this solves.** `pg_dump` and `pg_restore` are given a
connection string. When that string carries the password, the password is
passed as a **command-line argument**, and on Linux and macOS every local
account can read `/proc/<pid>/cmdline` while the command runs. For a real
database that window is minutes long.

The URL is still passed as an argument list, never through a shell, so there
is **no command-injection risk**. The issue is purely that the secret is
visible in the process table.

**The mechanism.** libpq reads a password from a `.pgpass` file when the
connection string does not carry one. The file is found through the
`PGPASSFILE` environment variable, and the password is then taken from the
file instead of the URL. So:

* the command line carries a **passwordless** connection string;
* the environment carries the **path** to the credential file;
* the password itself is in neither.

This was verified directly against a local PostgreSQL instance: with a
passwordless URL and `PGPASSFILE` set, libpq reports `password retrieved
from file`; without it, libpq prompts for a password.

**Why the file is created inside the private work directory.** The file holds
a database password, so it is created with `securetemp.private_file` - mode
`0o700`'s file counterpart `0o600` on Unix, applied at creation and not by a
later `chmod`, and a reduced DACL on Windows. On Unix the `0600` mode is not
a preference: libpq checks the file's mode and **ignores the file entirely**
if the group or other has any access, warning "password file has group or
world access; permissions should be u=rw (0600) or less". A loose file means
the tool does not work at all. On Windows libpq makes no permission check at
all, because it assumes the containing directory is protected - which is
exactly what `securetemp` provides.

Because the file lives in the work directory that the pipeline already
removes in a `finally` block, the credential is deleted on every exit path -
success, tool failure, and an exception raised by the caller - without this
module owning any cleanup of its own.

**The escaping rules are libpq's own.** They were read from the PostgreSQL
source (`src/interfaces/libpq/fe-connect.c`) rather than guessed:

* the line is `host:port:database:username:password`;
* a `:` or `\\` inside a field is escaped with `\\`;
* the first four fields are matched against the connection's parameters, and
  a bare `*` in one of them means "match anything";
* the password field is **not** matched that way - it is taken verbatim from
  the line and de-escaped by libpq afterwards, so a `*` in a password is
  already literal.

**Nothing here logs anything.** The password never appears in an error
message, a log line or a command line. The refusal messages name the
*problem*, never the secret.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from app.backup.securetemp import private_file, remove_quietly

#: The name of the credential file inside the private work directory.
PASSFILE_NAME = "pgpass"

#: The environment variable libpq reads the `.pgpass` path from.
PASSFILE_ENV_VAR = "PGPASSFILE"


class ConnectionPlanError(RuntimeError):
    """A connection could not be prepared for a command-line tool.

    The message names the problem and never carries a URL, a password or any
    other secret.
    """


@dataclass(frozen=True)
class ConnectionPlan:
    """How one command-line tool should reach the database.

    `dbname` is what goes on the command line. It never carries a password.
    `env` holds the **additions** to the process environment - the path to
    the credential file - and never the password itself.
    """

    #: The value for the tool's `--dbname` argument. Never carries a password.
    dbname: str

    #: The environment additions for the tool. Empty when there is no password.
    env: dict[str, str]

    #: The credential file, when one was created. None when there was no
    #: password to move.
    passfile_path: Path | None = None

    @property
    def has_credential_file(self) -> bool:
        """True when a credential file was written."""
        return self.passfile_path is not None


def escape_passfile_field(value: str) -> str:
    """Escape one field of a `.pgpass` line.

    The `.pgpass` format separates its fields with `:` and treats `\\` as an
    escape character, so **both** must be escaped inside a field:

    * `:` becomes `\\:`
    * `\\` becomes `\\\\`

    Every other character is literal.

    **This is the rule for the first four fields** - host, port, database and
    username. The password field is de-escaped separately, by libpq itself,
    after the line has matched.
    """
    return value.replace("\\", "\\\\").replace(":", "\\:")


def escape_passfile_password(value: str) -> str:
    """Escape the password field of a `.pgpass` line.

    The password field needs the same `:` and `\\` escaping as every other
    field, because the line is split on unescaped colons.

    **The `*` is deliberately NOT escaped here.** In the first four fields a
    bare `*` means "match anything", but the password field is never matched
    that way: libpq takes the password field verbatim from the line and
    de-escapes it afterwards. So `*` in a password is already literal, and
    escaping it would be harmless but pointless.

    This matters in the other direction: escaping `*` in the *username* would
    be wrong, because a username is matched against the connection's user
    name, and `\\*` would be compared as a literal `*` instead of the
    wildcard.
    """
    return value.replace("\\", "\\\\").replace(":", "\\:")


def _passfile_line(
    *,
    host: str,
    port: str,
    database: str,
    username: str,
    password: str,
) -> str:
    """One `.pgpass` line for one connection.

    The first four fields are matched by libpq against the connection's
    parameters, so they are escaped with the field rules. The password field
    is taken verbatim from the line and de-escaped by libpq afterwards, so it
    is escaped with the password rules.
    """
    return ":".join(
        (
            escape_passfile_field(host),
            escape_passfile_field(port),
            escape_passfile_field(database),
            escape_passfile_field(username),
            escape_passfile_password(password),
        )
    )


def _libpq_host(parsed) -> str:
    """The host as libpq's `.pgpass` file expects it.

    libpq matches the `.pgpass` host field against the host it is about to
    connect to. A Unix-socket connection has no such host, so the socket
    path is used instead - which is what libpq does when it compares the
    file's host field against a socket directory.
    """
    host = parsed.host
    if host:
        return host
    # A socket connection carries the socket path as a query parameter.
    socket_path = parsed.query.get("host")
    if socket_path:
        return str(socket_path)
    return "localhost"


def _libpq_port(parsed) -> str:
    """The port as the `.pgpass` file expects it.

    libpq matches the port field against the port it will connect to. A URL
    without a port uses the libpq default, so that default is what the file
    must name - otherwise the entry would not match.
    """
    if parsed.port is not None:
        return str(parsed.port)
    return "5432"


#: The driver names this module understands.
#:
#: `pg_dump` and `pg_restore` are libpq programs. They speak the PostgreSQL
#: wire protocol and nothing else, so a URL for any other database cannot be
#: handed to them.
_SUPPORTED_DRIVERS = ("postgresql", "postgres")


def _libpq_url(parsed) -> str:
    """The connection string as libpq expects it, **without a password**.

    The URL is rebuilt from its parts rather than rendered from the parsed
    URL, because rendering cannot express "no password at all": SQLAlchemy's
    `render_as_string(hide_password=True)` **replaces** the password with the
    three-character mask `***`. The result is `postgres:***@host`, and libpq
    reads that as the user `postgres` with the password `***` - so the
    command authenticates with the literal mask and fails, even though the
    correct password is sitting in the credential file.

    A genuinely passwordless URL is built instead: the username, host, port,
    database and query parameters are carried over unchanged, and the
    password component is simply **absent**, so the userinfo is `user@host`
    with no delimiter and libpq falls back to the credential file.

    The SQLAlchemy driver prefix (`postgresql+psycopg://`) is dropped, because
    `pg_dump` and `pg_restore` are libpq programs and do not understand it.
    """
    from sqlalchemy.engine.url import URL

    if parsed.drivername.split("+", 1)[0] not in _SUPPORTED_DRIVERS:
        raise ConnectionPlanError(
            "Refused: the connection URL names a database that pg_dump cannot "
            "read. Only a PostgreSQL URL is supported."
        )

    passwordless = URL.create(
        drivername="postgresql",
        username=parsed.username,
        host=parsed.host,
        port=parsed.port,
        database=parsed.database,
        query=dict(parsed.query),
    )
    return passwordless.render_as_string(hide_password=False)


@contextmanager
def connection_arguments(*, url: str, workdir: Path) -> Iterator[ConnectionPlan]:
    """Yield the command-line and environment for one database command.

    The credential file is created **inside `workdir`**, which is the private
    directory the pipeline already creates and already removes in a `finally`
    block. The credential therefore disappears with the directory, on every
    exit path - success, a tool failure, and an exception raised by the
    caller - without this module having to own any cleanup.

    The yielded `ConnectionPlan.env` holds only the **path** to the
    credential file. The password is never in the environment, and never in
    the command line.
    """
    from sqlalchemy.engine import make_url

    try:
        parsed = make_url(url)
    except Exception as exc:
        raise ConnectionPlanError(
            "Refused: the connection URL could not be parsed."
        ) from exc

    password = parsed.password
    if password is not None and password == "":
        # The URL carries a password delimiter but no password: `user:@host`.
        # That is ambiguous - it may be a password that was emptied by
        # accident, or a deliberate "no password" that only looks like one.
        # Neither reading can be turned into a safe command line, because a
        # URL that names a password but does not supply one leaves libpq to
        # prompt for it. The URL is refused rather than guessed at.
        raise ConnectionPlanError(
            "Refused: the connection URL names a password but does not supply "
            "one. The password cannot be kept out of the command line when it "
            "is missing, so the connection is refused."
        )

    if not password:
        # No secret to move. The URL is already safe to pass on the command
        # line, and no file is created.
        yield ConnectionPlan(dbname=_libpq_url(parsed), env={})
        return

    if not parsed.host and not parsed.query.get("host"):
        # A connection with no host at all cannot be described to a `.pgpass`
        # file, so the password would have to stay in the argument vector.
        # That is exactly what this module exists to prevent, so the backup
        # is refused instead.
        raise ConnectionPlanError(
            "Refused: the connection URL names no host, so its password cannot be "
            "kept out of the command line. A host is required."
        )

    line = _passfile_line(
        host=_libpq_host(parsed),
        port=_libpq_port(parsed),
        database=parsed.database or "",
        username=parsed.username or "",
        password=password,
    )

    try:
        passfile = private_file(workdir, PASSFILE_NAME)
    except Exception as exc:
        raise ConnectionPlanError(
            "Refused: the credential file could not be created."
        ) from exc

    try:
        # The file is written after it was created with the restrictive mode,
        # so the password is never in a world-readable file, not even for an
        # instant.
        passfile.write_text(line + "\n", encoding="utf-8")

        yield ConnectionPlan(
            dbname=_libpq_url(parsed),
            env={PASSFILE_ENV_VAR: str(passfile)},
            passfile_path=passfile,
        )
    finally:
        # The credential is removed as soon as the command is done. The work
        # directory is removed too, but this makes the guarantee local and
        # explicit rather than dependent on the caller's cleanup.
        remove_quietly(passfile)


__all__ = [
    "ConnectionPlan",
    "ConnectionPlanError",
    "PASSFILE_ENV_VAR",
    "PASSFILE_NAME",
    "connection_arguments",
    "escape_passfile_field",
    "escape_passfile_password",
]
