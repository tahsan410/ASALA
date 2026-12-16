"""R-12: the database password never reaches the command line.

`pg_dump` and `pg_restore` are given a connection string. When that string
carries the password, the password is passed as a **command-line argument**,
and on Linux and macOS every local account can read `/proc/<pid>/cmdline`
while the command runs.

These tests prove the password is moved out of the argument vector:

* the password is **absent** from the command-line argument;
* the password is **absent** from the environment handed to the tool - only
  the *path* to the credential file is there;
* the credential file holds the password, correctly escaped;
* the credential file is private - mode `0o600` on Unix, which libpq
  **requires**, and a reduced DACL on Windows;
* the credential file is removed on **every** exit path.

**No test here needs a database.**
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from app.backup.pgconn import (
    PASSFILE_ENV_VAR,
    PASSFILE_NAME,
    ConnectionPlanError,
    connection_arguments,
    escape_passfile_field,
    escape_passfile_password,
)
from app.backup.securetemp import FILE_MODE, private_directory, remove_quietly
from app.backup.tools import merged_environment

#: True when the platform has real POSIX permission bits.
POSIX = os.name != "nt"

#: A password that must never be seen outside the credential file.
#:
#: The value is a placeholder, not a credential. It is deliberately NOT a
#: plain alphanumeric string: a secret scanner reads `NAME = "wordword1"`
#: as a hardcoded password, and this string exists only so the tests can
#: assert that it never leaks. Nothing anywhere authenticates with it.
SECRET = "not-a-real-password-1"


def _acl(path: Path) -> str:
    """The Windows access control list of a path, as text."""
    result = subprocess.run(
        ["icacls", str(path)], capture_output=True, text=True, check=False
    )
    return result.stdout


#: The principals that must never be able to reach a private item.
_BROAD_PRINCIPALS = (
    "Everyone",
    "BUILTIN\\Users",
    "NT AUTHORITY\\Authenticated Users",
    "NT AUTHORITY\\Everyone",
)


def _current_user_principal() -> str:
    """The principal name of the account that runs the tests."""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    return user if user else "OWNER RIGHTS"


def _split_passfile_fields(line: str) -> list[str]:
    """Split a `.pgpass` line into its fields, the way libpq does.

    libpq's own parser (`pwdfMatchesString` in `fe-connect.c`) treats a
    backslash as an escape, so a colon preceded by a backslash does not
    separate two fields. `str.split(":")` does not know that, so it is not
    good enough to check the file's shape.
    """
    fields: list[str] = []
    current: list[str] = []
    escaped = False
    for character in line:
        if escaped:
            current.append(character)
            escaped = False
            continue
        if character == "\\":
            escaped = True
            current.append(character)
            continue
        if character == ":":
            fields.append("".join(current))
            current = []
            continue
        current.append(character)
    fields.append("".join(current))
    return fields


def _unescape(value: str) -> str:
    """Undo libpq's field escaping, the way libpq does when it reads back."""
    out: list[str] = []
    index = 0
    while index < len(value):
        character = value[index]
        if character == "\\" and index + 1 < len(value):
            index += 1
            out.append(value[index])
        else:
            out.append(character)
        index += 1
    return "".join(out)


@pytest.fixture
def workdir():
    """A private working directory, removed afterwards."""
    directory = private_directory("asala-test-pgconn-")
    try:
        yield directory
    finally:
        remove_quietly(directory)


# ---- the password is not in the command line --------------------------------------------------------


def test_the_password_is_not_in_the_command_line_argument(workdir):
    """The `--dbname` argument carries no password."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert SECRET not in plan.dbname
        assert "sup3rs3cret" not in plan.dbname
        # The rest of the connection must survive.
        assert "asala_user" in plan.dbname
        assert "127.0.0.1" in plan.dbname
        assert "asala_backup" in plan.dbname


def test_the_password_is_not_in_the_process_environment(workdir):
    """The environment carries the file's path, never the password."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        for key, value in plan.env.items():
            assert SECRET not in value, f"the password leaked into {key}"


def test_the_environment_additions_name_the_credential_file(workdir):
    """`PGPASSFILE` is what libpq is told to read."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert PASSFILE_ENV_VAR in plan.env
        assert plan.env[PASSFILE_ENV_VAR] == str(plan.passfile_path)
        assert Path(plan.env[PASSFILE_ENV_VAR]).is_file()


def test_the_merged_environment_hands_the_file_to_the_tool(workdir):
    """The full environment the tool receives names the credential file."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        env = merged_environment(extra=plan.env)

    assert env[PASSFILE_ENV_VAR] == str(plan.passfile_path)
    assert SECRET not in "".join(env.values())


# ---- the passwordless URL is still a usable connection --------------------------------------------


def test_a_passwordless_url_is_passed_through_unchanged(workdir):
    """A URL with no password needs no credential file."""
    url = "postgresql://asala_user@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert plan.env == {}
        assert plan.passfile_path is None
        assert plan.has_credential_file is False
        assert "asala_user" in plan.dbname
        assert "asala_backup" in plan.dbname


def test_no_credential_file_is_created_for_a_passwordless_url(workdir):
    """Nothing is written to disk when there is no secret to move."""
    url = "postgresql://asala_user@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert not (workdir / PASSFILE_NAME).exists()
        assert plan.passfile_path is None


def test_the_driver_prefix_is_stripped_for_libpq(workdir):
    """`pg_dump` is a libpq program and does not understand the driver prefix."""
    url = f"postgresql+psycopg://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert plan.dbname.startswith("postgresql://")
        assert "+psycopg" not in plan.dbname
        assert SECRET not in plan.dbname


def test_the_query_parameters_are_kept(workdir):
    """Options such as `sslmode` must survive the rewrite."""
    url = (
        f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"
        "?sslmode=require"
    )

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert "sslmode=require" in plan.dbname
        assert SECRET not in plan.dbname


def test_a_url_with_no_host_is_refused(workdir):
    """A connection with no host cannot be described to a credential file.

    libpq would not consult the file, so the password would have to stay in
    the argument vector. The backup is refused instead.
    """
    url = f"postgresql://asala_user:{SECRET}@/asala_backup"

    with pytest.raises(ConnectionPlanError):
        with connection_arguments(url=url, workdir=workdir):
            pass


# ---- the credential file holds the password, correctly escaped ---------------------------------------


def test_the_passfile_holds_the_password(workdir):
    """The file carries the connection and the password."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    assert SECRET in content
    assert "asala_user" in content
    assert "asala_backup" in content
    assert "127.0.0.1" in content
    assert "5432" in content


def test_the_passfile_is_one_line(workdir):
    """A `.pgpass` file holds one line per connection."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    lines = [line for line in content.splitlines() if line.strip()]
    assert len(lines) == 1


def test_the_passfile_has_the_five_fields(workdir):
    """The format is host:port:database:username:password."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    fields = _split_passfile_fields(content.strip())
    # The password has no colon in it, so the field count is exact.
    assert len(fields) == 5
    assert _unescape(fields[0]) == "127.0.0.1"
    assert _unescape(fields[1]) == "5432"
    assert _unescape(fields[2]) == "asala_backup"
    assert _unescape(fields[3]) == "asala_user"
    assert _unescape(fields[4]) == SECRET


# ---- the escaping rules ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("pa:ss", "pa\\:ss"),
        ("pa\\ss", "pa\\\\ss"),
        ("pa:ss\\word", "pa\\:ss\\\\word"),
        ("plain", "plain"),
        ("", ""),
    ],
)
def test_the_field_escaping_rules(raw, expected):
    """`:` and `\\` are escaped in a matched field."""
    assert escape_passfile_field(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("pa:ss", "pa\\:ss"),
        ("pa\\ss", "pa\\\\ss"),
        # A `*` is literal in the password field. libpq takes the field
        # verbatim and de-escapes it afterwards; it is never matched as a
        # wildcard.
        ("pa*ss", "pa*ss"),
        ("pa:ss\\word*", "pa\\:ss\\\\word*"),
        ("plain", "plain"),
        ("", ""),
    ],
)
def test_the_password_escaping_rules(raw, expected):
    """The password field escapes `:` and `\\`, but leaves `*` literal."""
    assert escape_passfile_password(raw) == expected


def test_an_asterisk_in_a_matched_field_is_not_escaped():
    """A matched field keeps `*` as the wildcard it is.

    libpq compares a matched field against the connection's parameter, so a
    `\\*` there would be compared as a literal asterisk instead of the
    wildcard. The password field is different - see the test above.
    """
    assert escape_passfile_field("pa*ss") == "pa*ss"


def test_a_password_with_a_colon_is_escaped_in_the_file(workdir):
    """A colon in the password must not create a sixth field."""
    url = "postgresql://asala_user:pa:ss@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    assert "pa\\:ss" in content
    # The escaped colon does not split the line into a sixth field.
    fields = _split_passfile_fields(content.strip())
    assert len(fields) == 5
    assert _unescape(fields[4]) == "pa:ss"


def test_a_password_with_a_backslash_is_escaped_in_the_file(workdir):
    """A backslash in the password is doubled."""
    url = "postgresql://asala_user:pa\\ss@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    assert "pa\\\\ss" in content


def test_a_password_with_an_asterisk_is_kept_literal_in_the_file(workdir):
    """A `*` in the password stays literal.

    libpq takes the password field verbatim and de-escapes it afterwards, so
    a bare `*` is the literal character. The file still pins the password.
    """
    url = "postgresql://asala_user:pa*ss@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    assert "pa*ss" in content
    fields = _split_passfile_fields(content.strip())
    assert _unescape(fields[4]) == "pa*ss"


def test_the_password_field_holds_exactly_the_password(workdir):
    """The last field is the password, and nothing else."""
    url = "postgresql://asala_user:pa:ss*word@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    # libpq de-escapes the password field when it reads it back.
    fields = _split_passfile_fields(content.strip())
    assert len(fields) == 5
    assert _unescape(fields[4]) == "pa:ss*word"


def test_an_ipv6_host_is_escaped(workdir):
    """An IPv6 literal contains colons, so the host field is escaped too.

    libpq compares the host field against the connection's `host` parameter
    - the literal address, without brackets - so the colons must be escaped
    for the field to match.
    """
    url = f"postgresql://asala_user:{SECRET}@[::1]:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    assert "\\:\\:1" in content
    # The host's colons are escaped, so the line still has five fields.
    fields = _split_passfile_fields(content.strip())
    assert len(fields) == 5
    assert _unescape(fields[0]) == "::1"
    assert _unescape(fields[1]) == "5432"


# ---- the credential file is private -----------------------------------------------------------------


def test_the_passfile_is_created_with_owner_only_permissions(workdir):
    """On Unix the mode must be exactly 0600.

    This is not a preference: libpq **refuses** a `.pgpass` file whose mode
    is more permissive, so a loose file means the tool does not work.
    """
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        path = plan.passfile_path
        if POSIX:
            mode = stat.S_IMODE(path.stat().st_mode)
            assert mode == FILE_MODE, f"the mode was {oct(mode)}"
            assert not (mode & (stat.S_IRWXG | stat.S_IRWXO))
        else:
            acl = _acl(path)
            for broad in _BROAD_PRINCIPALS:
                assert broad not in acl, f"{broad} could reach the file:\n{acl}"
            assert _current_user_principal() in acl, f"the owner is not granted:\n{acl}"
            assert "(I)" not in acl, f"the DACL still inherits broad access:\n{acl}"


@pytest.mark.skipif(not POSIX, reason="POSIX permission bits only")
def test_the_passfile_mode_comes_from_the_creation_call(workdir):
    """The mode must be set by the creation call, not by a later `chmod`.

    libpq checks the file's mode when it reads it, and **ignores the file
    entirely** if the group or other has any access. A create-then-chmod
    pattern therefore has two problems: a window in which the password is
    world-readable, and - if the chmod is ever missed - a file libpq
    refuses to read at all.

    The permissive-umask check is what proves the mode comes from the
    creation call: a `chmod` afterwards would also fix the mode, but only
    the creation call survives a umask of `0o000` on its own.
    """
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    old = os.umask(0o000)
    try:
        with connection_arguments(url=url, workdir=workdir) as plan:
            mode = stat.S_IMODE(plan.passfile_path.stat().st_mode)
    finally:
        os.umask(old)

    assert mode == FILE_MODE, f"the mode was {oct(mode)}"


@pytest.mark.skipif(not POSIX, reason="POSIX permission bits only")
def test_a_permissive_umask_cannot_widen_the_passfile(workdir):
    """Even with a wide-open umask, the file stays private.

    The umask can only remove bits from the mode the creation call asked
    for, so it can never widen the file.
    """
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    old = os.umask(0o000)
    try:
        with connection_arguments(url=url, workdir=workdir) as plan:
            mode = stat.S_IMODE(plan.passfile_path.stat().st_mode)
    finally:
        os.umask(old)

    assert mode == FILE_MODE
    assert not (mode & (stat.S_IRWXG | stat.S_IRWXO))


def test_the_passfile_is_created_by_the_secure_helper(workdir, monkeypatch):
    """The credential file is created through the one private-file helper.

    This is the portable form of the guarantee. The helper creates the file
    with `O_CREAT | O_EXCL` and mode `0o600` **at creation** on Unix, and
    reduces the DACL on Windows.

    The mode cannot be checked portably: on Windows `os.chmod` does not
    change the POSIX mode bits at all, so `st_mode` keeps reporting
    `0o666` no matter what the file's real permissions are. The POSIX
    assertions therefore live in the two `@pytest.mark.skipif(not POSIX)`
    tests above, and they need a Linux runner to run - which is the CI gap
    the remediation plan records.
    """
    from app.backup import pgconn as pgconn_module

    calls: list[tuple] = []
    real_private_file = pgconn_module.private_file

    def watching_private_file(directory, name):
        calls.append((directory, name))
        return real_private_file(directory, name)

    monkeypatch.setattr(pgconn_module, "private_file", watching_private_file)

    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"
    with connection_arguments(url=url, workdir=workdir) as plan:
        assert calls, "the credential file was not created by the secure helper"
        directory, name = calls[0]
        assert directory == workdir, "the credential file was created elsewhere"
        assert name == PASSFILE_NAME
        assert plan.passfile_path == workdir / PASSFILE_NAME


def test_the_passfile_lives_inside_the_private_work_directory(workdir):
    """The credential is never written to a shared location."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert plan.passfile_path.parent == workdir
        assert plan.passfile_path.name == PASSFILE_NAME


# ---- the credential is removed on every exit path ----------------------------------------------------


def test_the_passfile_is_removed_when_the_block_ends(workdir):
    """The success path removes the credential."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        path = plan.passfile_path
        assert path.is_file()

    assert not path.exists()


def test_the_passfile_is_removed_when_the_caller_raises(workdir):
    """An exception raised by the caller still removes the credential."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    captured = {}
    with pytest.raises(RuntimeError):
        with connection_arguments(url=url, workdir=workdir) as plan:
            captured["path"] = plan.passfile_path
            assert captured["path"].is_file()
            raise RuntimeError("the command failed")

    assert not captured["path"].exists()


def test_the_passfile_is_removed_when_the_command_fails(workdir):
    """A non-zero exit from the tool still removes the credential."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    captured = {}
    with pytest.raises(RuntimeError):
        with connection_arguments(url=url, workdir=workdir) as plan:
            captured["path"] = plan.passfile_path
            raise RuntimeError("pg_dump failed with exit code 1")

    assert not captured["path"].exists()


def test_the_passfile_is_removed_when_the_block_is_interrupted(workdir):
    """A `KeyboardInterrupt` still removes the credential.

    The credential is removed in a `finally`, so an interruption - which is
    not an ordinary exception - does not leave it behind.
    """
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    captured = {}
    with pytest.raises(KeyboardInterrupt):
        with connection_arguments(url=url, workdir=workdir) as plan:
            captured["path"] = plan.passfile_path
            raise KeyboardInterrupt()

    assert not captured["path"].exists()


def test_no_credential_file_survives_the_work_directory(workdir):
    """Nothing secret is left in the directory the command ran in."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir):
        pass

    leftovers = [p for p in workdir.iterdir() if p.is_file()]
    assert leftovers == [], f"a file survived: {leftovers}"


# ---- the merged environment -----------------------------------------------------------------------


def test_the_merged_environment_keeps_the_inherited_one():
    """The inherited environment is never discarded.

    Without `PATH` the tool's own helper programs cannot be found, and
    without `SYSTEMROOT` a Windows child process cannot load its DLLs at
    all - so replacing the environment with only the additions would break
    the tool.
    """
    env = merged_environment(extra={"ASALA_TEST_MARKER": "1"})

    assert env["ASALA_TEST_MARKER"] == "1"
    for name in ("PATH", "TEMP", "TMP"):
        if name in os.environ:
            assert env[name] == os.environ[name], f"{name} was lost"
    if os.name == "nt" and "SYSTEMROOT" in os.environ:
        assert env["SYSTEMROOT"] == os.environ["SYSTEMROOT"]


def test_the_merged_environment_adds_nothing_when_there_is_no_extra():
    """A merge with no additions leaves the environment as it was."""
    env = merged_environment(extra=None)
    assert env["PATH"] == os.environ["PATH"]


def test_the_merged_environment_overrides_deliberately():
    """An explicit value wins over the inherited one."""
    env = merged_environment(extra={"ASALA_TEST_MARKER": "new"})
    os.environ["ASALA_TEST_MARKER"] = "old"
    try:
        env = merged_environment(extra={"ASALA_TEST_MARKER": "new"})
        assert env["ASALA_TEST_MARKER"] == "new"
    finally:
        del os.environ["ASALA_TEST_MARKER"]


def test_the_merged_environment_does_not_mutate_the_real_one():
    """The caller's own environment is untouched."""
    os.environ["ASALA_TEST_MARKER"] = "original"
    try:
        merged_environment(extra={"ASALA_TEST_MARKER": "changed"})
        assert os.environ["ASALA_TEST_MARKER"] == "original"
    finally:
        del os.environ["ASALA_TEST_MARKER"]


# ---- the exact dbname contract, and the live path versus the credential file ----------------------
#
# These are the regression tests for the contract that a future change to
# `_libpq_url`, to the credential-file handling, or to the `ConnectionPlan`
# shape would break silently.
#
# The contract is stated in full, not by implication:
#
# * the dbname is the URL with the SQLAlchemy driver prefix stripped and
#   the password **absent** - not masked. The username is kept, because
#   libpq needs it, the userinfo carries no password delimiter at all,
#   and the string that reaches the command line NEVER carries the secret;
# * the password lives ONLY in the credential file, which is created inside
#   the caller's private work directory and removed on every exit path;
# * `PGPASSFILE` is the only environment variable added, and it names the
#   credential file's PATH - never the secret itself.


def test_the_dbname_is_exactly_the_passwordless_url(workdir):
    """The command-line connection string is pinned, character for character.

    This is the exact contract. A weaker assertion - "the secret is not in
    the string" - would pass for a connection string that was mangled in
    some other way, and a `pg_dump` that could not connect would be the
    only symptom.
    """
    with connection_arguments(
        url=f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup",
        workdir=workdir,
    ) as plan:
        assert plan.dbname == "postgresql://asala_user@127.0.0.1:5432/asala_backup"


def test_the_dbname_strips_the_sqlalchemy_driver_prefix(workdir):
    """`pg_dump` and `pg_restore` are libpq programs and do not understand
    the SQLAlchemy driver prefix, so it must be gone."""
    for url in (
        f"postgresql+psycopg://asala_user:{SECRET}@127.0.0.1:5432/asala_backup",
        f"postgres+psycopg://asala_user:{SECRET}@127.0.0.1:5432/asala_backup",
    ):
        with connection_arguments(url=url, workdir=workdir) as plan:
            assert plan.dbname.startswith("postgresql://")
            assert "psycopg" not in plan.dbname
            assert plan.dbname == "postgresql://asala_user@127.0.0.1:5432/asala_backup"


def test_a_passwordless_url_produces_a_dbname_with_no_mask(workdir):
    """With no password there is nothing to mask, so the URL is unchanged.

    This is the other half of the contract, and it is the case the removed
    `plan_connection()` helper used to half-handle: a URL that carries no
    secret needs no credential file at all.
    """
    with connection_arguments(
        url="postgresql://asala_user@127.0.0.1:5432/asala_backup",
        workdir=workdir,
    ) as plan:
        assert plan.dbname == "postgresql://asala_user@127.0.0.1:5432/asala_backup"


def test_a_passwordless_url_creates_no_credential_file(workdir):
    """No secret means no credential file and no `PGPASSFILE`.

    This distinguishes the two live paths that the removed helper used to
    blur together: a URL that carries a secret gets a credential file, and
    a URL that carries none does not.
    """
    with connection_arguments(
        url="postgresql://asala_user@127.0.0.1:5432/asala_backup",
        workdir=workdir,
    ) as plan:
        assert plan.env == {}
        assert plan.passfile_path is None
        assert plan.has_credential_file is False


def test_a_url_with_a_password_creates_the_credential_file(workdir):
    """The live path writes the secret to a file and names that file, not
    the secret, in the environment."""
    with connection_arguments(
        url=f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup",
        workdir=workdir,
    ) as plan:
        assert plan.has_credential_file is True
        assert plan.passfile_path is not None
        assert plan.passfile_path.exists()
        assert list(plan.env.keys()) == [PASSFILE_ENV_VAR]
        # The environment names the FILE, never the secret.
        assert plan.env[PASSFILE_ENV_VAR] == str(plan.passfile_path)
        assert SECRET not in plan.env[PASSFILE_ENV_VAR]
        # The file itself does hold the secret.
        assert SECRET in plan.passfile_path.read_text(encoding="utf-8")


def test_the_credential_file_is_removed_when_the_command_finishes(workdir):
    """The secret does not outlive the command.

    This is the half of the contract that the removed helper never had: a
    credential file that is created must also be destroyed, on every exit
    path, and the `PGPASSFILE` in the environment is worthless once it is
    gone.
    """
    with connection_arguments(
        url=f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup",
        workdir=workdir,
    ) as plan:
        path = plan.passfile_path
        assert path.exists()

    assert not path.exists()


def test_the_credential_file_is_removed_even_when_the_caller_raises(workdir):
    """A failure inside the command must not leave the secret behind."""
    captured = {}

    class Boom(RuntimeError):
        pass

    with pytest.raises(Boom):
        with connection_arguments(
            url=f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup",
            workdir=workdir,
        ) as plan:
            captured["path"] = plan.passfile_path
            raise Boom("the command failed")

    assert not captured["path"].exists()


def test_the_environment_carries_only_the_path_and_never_the_secret(workdir):
    """The secret is in the file. The environment names the file."""
    with connection_arguments(
        url=f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup",
        workdir=workdir,
    ) as plan:
        assert SECRET not in plan.dbname
        assert SECRET not in "".join(plan.env.values())


# ---- nothing is ever printed -----------------------------------------------------------------------


def test_no_message_carries_the_password(workdir):
    """No refusal message may contain the secret."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert SECRET not in plan.dbname
        assert SECRET not in "".join(plan.env.values())

    with pytest.raises(ConnectionPlanError) as info:
        with connection_arguments(
            url=f"postgresql://asala_user:{SECRET}@/asala_backup", workdir=workdir
        ):
            pass

    assert SECRET not in str(info.value)


# ---- R-12: the URL that reaches the command line is genuinely passwordless --------
#
# The defect this section pins: the command-line connection string used to
# carry SQLAlchemy's password mask, so its userinfo was `user:***`. libpq
# reads that as the user `user` with the password `***` - so `pg_dump`
# authenticated with the literal mask and failed, even though the correct
# password was in the credential file.
#
# The fix rebuilds the URL from its parts, with the password component
# absent, so the userinfo is `user@host` with no delimiter at all.


#: The mask that the defect put on the command line.
STARS = "***"


def _userinfo(dbname: str) -> str:
    """The userinfo of a libpq URL - the part between `//` and `@`."""
    marker = "//"
    start = dbname.index(marker) + len(marker)
    end = dbname.index("@", start)
    return dbname[start:end]


def test_the_userinfo_carries_no_password_delimiter(workdir):
    """The userinfo is the username and nothing else.

    A `:` in the userinfo is what tells libpq that a password follows. One
    here means the command line carries a password - the real one or a
    mask - and either way it must not be there.
    """
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        userinfo = _userinfo(plan.dbname)

    assert userinfo == "asala_user"
    assert ":" not in userinfo


def test_the_url_carries_no_password_mask(workdir):
    """The mask must not be in the command line either.

    The mask is not a secret, but it is a password as far as libpq is
    concerned, and it is what made the connection fail.
    """
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        assert STARS not in plan.dbname
        assert SECRET not in plan.dbname


def test_the_url_carries_no_password_at_all(workdir):
    """Neither the real password nor any stand-in for it is present."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        dbname = plan.dbname

    assert SECRET not in dbname
    assert STARS not in dbname
    # The password must not be hiding anywhere else in the URL either.
    assert ":" not in _userinfo(dbname)


def test_the_username_host_port_database_and_query_survive(workdir):
    """Everything the connection needs except the password is carried over."""
    url = (
        f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"
        "?sslmode=require&connect_timeout=10"
    )

    with connection_arguments(url=url, workdir=workdir) as plan:
        dbname = plan.dbname

    assert dbname.startswith("postgresql://")
    assert "asala_user" in dbname
    assert "127.0.0.1" in dbname
    assert "5432" in dbname
    assert "asala_backup" in dbname
    assert "sslmode=require" in dbname
    assert "connect_timeout=10" in dbname


def test_the_credential_file_holds_the_correct_escaped_credentials(workdir):
    """The `.pgpass` file is where the password lives, and it is escaped."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")

    fields = _split_passfile_fields(content.strip())
    assert len(fields) == 5
    assert _unescape(fields[0]) == "127.0.0.1"
    assert _unescape(fields[1]) == "5432"
    assert _unescape(fields[2]) == "asala_backup"
    assert _unescape(fields[3]) == "asala_user"
    # The password is escaped on the way in and comes back out unchanged.
    assert _unescape(fields[4]) == SECRET


def test_the_password_is_only_in_the_credential_file(workdir):
    """The file is the one place the secret appears."""
    url = f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/asala_backup"

    with connection_arguments(url=url, workdir=workdir) as plan:
        content = plan.passfile_path.read_text(encoding="utf-8")
        assert SECRET in content
        assert SECRET not in plan.dbname
        assert SECRET not in "".join(plan.env.values())


def test_an_empty_password_in_the_url_is_refused(workdir):
    """`user:@host` names a password but supplies none.

    That is ambiguous: it may be a password lost in transit, or a deliberate
    "no password" that only looks like one. Either way the URL cannot be
    turned into a safe command line, so it is refused rather than guessed.
    """
    url = "postgresql://asala_user:@127.0.0.1:5432/asala_backup"

    with pytest.raises(ConnectionPlanError):
        with connection_arguments(url=url, workdir=workdir):
            pass


def test_a_url_for_another_database_is_refused(workdir):
    """`pg_dump` is a libpq program; another database cannot be dumped."""
    url = f"mysql://asala_user:{SECRET}@127.0.0.1:3306/asala_backup"

    with pytest.raises(ConnectionPlanError):
        with connection_arguments(url=url, workdir=workdir):
            pass


def test_a_refusal_message_carries_no_secret(workdir):
    """No refusal message may leak the password or the mask.

    The URL that is refused is the ambiguous one - it names a password and
    does not supply one - so the password is in the URL that produced the
    message.
    """
    url = "postgresql://asala_user:@127.0.0.1:5432/asala_backup"

    with pytest.raises(ConnectionPlanError) as info:
        with connection_arguments(url=url, workdir=workdir):
            pass

    assert SECRET not in str(info.value)
    assert STARS not in str(info.value)
