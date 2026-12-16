"""Private temporary files and directories for sensitive backup material.

The backup tool writes two kinds of sensitive material to disk:

* the **plaintext dump** - every customer row, unencrypted;
* the **converted age identity** - the private key, in plugin form.

Neither may be readable by another user on the machine while it exists, and
neither may survive the operation that created it.

**Why the standard helpers are not enough.** `tempfile.mkdtemp` and
`tempfile.mkstemp` create their files with the process umask in force, which
on a default Windows install and on a default Linux shell means *everyone* on
the machine can read them. Creating a file and then calling `os.chmod` on it
is worse: there is a window between the two calls in which the file is
world-readable, and a local attacker can win that race.

This module therefore applies the restriction **at creation time**:

* on **Unix**, the directory is created with `os.mkdir(..., mode=0o700)` and
  the file with `os.open(..., O_CREAT | O_EXCL, 0o600)`, so the item is
  never visible to other users at any point;
* on **Windows**, POSIX mode bits are meaningless - `os.chmod` on Windows
  does not change the access control list at all - so the restriction is a
  real DACL. The item is created inside a directory whose DACL has already
  been reduced to the current user, and the item's own DACL is reduced as
  well with `icacls /inheritance:r /grant <user>:(F)`.

**Known limitation (Windows, fail-open on the ACL step).** Windows is
hardened on a best-effort basis. If `icacls` is unavailable or refuses, the
code falls back to the inherited DACL of the already-private parent
directory rather than failing the backup; the directory is always created
inside the per-user temporary directory, never a shared one. The
consequence is stated plainly: on Windows the *explicit* DACL reduction is
**not** guaranteed, and the guarantee that actually holds is the
per-user temporary directory's own inherited DACL. This is deliberately
left as-is for now, because refusing the backup when `icacls` cannot be
run would turn a hardening step into an availability failure on a locked
down machine - and the fallback still confines the material to the user's
own profile directory. It is recorded here as a limitation to revisit
before the backup tooling is ever pointed at a production database, where
the surrounding machine is shared rather than a single developer's laptop.

On Unix there is no such fallback: the mode is applied by the creation call
itself, so the guarantee holds unconditionally.

**Nothing here ever prints a path that could hold a secret**, and no error
message carries file contents.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

#: The mode a private directory gets on Unix.
DIRECTORY_MODE = 0o700

#: The mode a private file gets on Unix.
FILE_MODE = 0o600

#: True when the platform has real POSIX permission bits.
_POSIX = os.name != "nt"


class SecureTempError(RuntimeError):
    """A private temporary item could not be created.

    The message names the problem, never a path that could hold a secret.
    """


def _current_user() -> str:
    """The account that owns the running process, as Windows knows it.

    Returns an empty string when the account cannot be determined, which
    makes the Windows hardening a no-op rather than a wrong grant.
    """
    for variable in ("USERNAME", "USER"):
        value = os.environ.get(variable)
        if value:
            return value
    try:
        return os.getlogin()
    except OSError:
        return ""


def harden_windows_acl(path: Path, *, is_directory: bool) -> bool:
    """Reduce a Windows item's DACL to the current user.

    Returns True when the DACL was reduced, False when it could not be. The
    caller treats a False as "the inherited, already-private parent DACL
    still applies", never as a failure of the backup.
    """
    if sys.platform != "win32":
        return False

    user = _current_user()
    if not user:
        return False

    grant = f"{user}:(OI)(CI)(F)" if is_directory else f"{user}:(F)"
    try:
        result = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant", grant],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def restrict_unix(path: Path, mode: int) -> None:
    """Apply a Unix mode to an item.

    This is a *belt and braces* step for Unix. The mode is already correct
    from the moment of creation, so this only matters if the process umask
    was unusually permissive at creation time. It is never the only defence.
    """
    if not _POSIX:
        return
    try:
        os.chmod(path, mode)
    except OSError:
        # The item is still private from creation on a normal platform.
        pass


def private_directory(prefix: str) -> Path:
    """Create a private directory that only this user can enter.

    The directory is private from the moment it exists. On Windows its DACL
    is reduced to the current user, and anything created inside it inherits
    that restriction.
    """
    parent = Path(tempfile.gettempdir())
    candidate = parent / f"{prefix}{os.urandom(8).hex()}"
    try:
        # The mode is applied by the creation call itself on Unix, so the
        # directory is never briefly world-accessible.
        candidate.mkdir(mode=DIRECTORY_MODE, parents=False, exist_ok=False)
    except FileExistsError:
        # The random name collided. Try once more with a fresh name.
        candidate = parent / f"{prefix}{os.urandom(8).hex()}"
        try:
            candidate.mkdir(mode=DIRECTORY_MODE, parents=False, exist_ok=False)
        except OSError as exc:
            raise SecureTempError(
                "Refused: a private temporary directory could not be created."
            ) from exc
    except OSError as exc:
        raise SecureTempError(
            "Refused: a private temporary directory could not be created."
        ) from exc

    restrict_unix(candidate, DIRECTORY_MODE)
    harden_windows_acl(candidate, is_directory=True)
    return candidate


def private_file(directory: Path, name: str) -> Path:
    """Create a private, empty file inside a private directory.

    The file is created with `O_CREAT | O_EXCL` and mode `0o600`, so it is
    never world-readable even for an instant. On Windows the file inherits
    the private parent's DACL and its own DACL is reduced as well.
    """
    path = directory / name
    try:
        # O_EXCL means the file is created by this call and by no other, so
        # no other process can have written to it first.
        descriptor = os.open(
            path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, FILE_MODE
        )
    except FileExistsError as exc:
        raise SecureTempError(
            "Refused: the private temporary file already exists."
        ) from exc
    except OSError as exc:
        raise SecureTempError(
            "Refused: a private temporary file could not be created."
        ) from exc

    try:
        os.close(descriptor)
    except OSError:
        pass

    restrict_unix(path, FILE_MODE)
    harden_windows_acl(path, is_directory=False)
    return path


def private_file_path(directory: Path, name: str) -> str:
    """The path a tool should be asked to write to.

    Some external tools refuse to overwrite an existing file. This returns
    the path of a file that does **not** exist yet, inside a private
    directory. The caller creates the file itself, so the content is written
    into a private location from the first byte.
    """
    return str(directory / name)


def remove_quietly(path: Path | str | None) -> None:
    """Delete a file or directory, ignoring anything that is already gone.

    Used on cleanup paths, where a failure to delete must not mask the
    original error.
    """
    if path is None:
        return
    target = Path(path)
    try:
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        else:
            target.unlink(missing_ok=True)
    except OSError:
        pass


def remove_contents_quietly(directory: Path) -> None:
    """Delete every file inside a directory, then the directory itself."""
    remove_quietly(directory)
