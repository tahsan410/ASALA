"""age encryption for a backup artifact.

Two age binaries are involved and they do different jobs:

* `age` encrypts and decrypts.
* `age-plugin-pq` converts a native post-quantum identity into a **plugin**
  identity, which is the form `age -d -i` accepts.

**Why the plugin step exists.** age v1.4.0's `age-keygen` generates a
post-quantum key by default. Its native public key is a long `age1pq1...`
string and its native private key is an `AGE-SECRET-KEY-PQ-...` line, which
`age -d` does not accept directly. The private key must first be converted
with `age-plugin-pq -identity`, which writes an `AGE-SECRET-KEY-1...` line
that `age -d -i` understands.

This module therefore handles **two** shapes of key material:

* a **recipient** - the public key string, which may be a standard
  `age1...` key or the long `age1pq1...` post-quantum key. Either may be
  given, and both are accepted for encryption.
* an **identity** - the private key file used for decryption. It may already
  be a plugin identity, or it may be a native identity that has to be
  converted first. The conversion is done into a temporary file that is
  deleted immediately afterwards.

**The private key never leaves the machine that holds it.** This module never
prints it, never copies it anywhere except the temporary conversion file, and
never includes it in a log line or an error message.

The conversion file is created inside a **private directory** that only the
current user can enter, and the directory - and the file inside it - are
removed on every exit path: success, failure, and an exception raised by the
caller. On Unix that means mode `0o700` for the directory and `0o600` for
the file, applied at creation rather than by a later `chmod`. On Windows it
means a real access control list, because POSIX mode bits do not change a
Windows DACL. See `app.backup.securetemp`.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from app.backup.securetemp import (
    FILE_MODE,
    harden_windows_acl,
    private_directory,
    remove_quietly,
    restrict_unix,
)
from app.backup.tools import environment_with_path

#: A standard age recipient: `age1` plus 58 bech32 characters.
STANDARD_RECIPIENT_PATTERN = re.compile(r"^age1[0-9a-z]{58}$")

#: A post-quantum age recipient: `age1pq1` plus a long bech32 payload.
PQ_RECIPIENT_PATTERN = re.compile(r"^age1pq1[0-9a-z]+$")

#: Any age recipient this module will accept.
RECIPIENT_PATTERN = re.compile(r"^age1[0-9a-z]+$")

#: A private identity line this module can recognise.
#:
#: Two shapes exist. The standard age plugin identity is
#: `AGE-SECRET-KEY-1...`, and the post-quantum plugin identity that
#: `age-plugin-pq` writes is `AGE-PLUGIN-PQ-1...`. Both are accepted.
IDENTITY_PATTERN = re.compile(r"^(?:AGE-SECRET-KEY-1|AGE-PLUGIN-PQ-1)[0-9A-Z]+$")

#: A native post-quantum private identity line.
PQ_IDENTITY_PATTERN = re.compile(r"^AGE-SECRET-KEY-PQ-[0-9A-Z]+$")


class AgeError(RuntimeError):
    """age failed, or the key material was not usable.

    The message never contains the key, the passphrase or a file's contents.
    """


def _run(cmd: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run a program, capture its output, and never echo it unfiltered.

    age's own error messages can echo the recipient it was given. The
    recipient is a public key and is not secret, but the function that
    raised this error may have been handed a secret instead, so the raw
    output is never included in the exception.
    """
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        raise AgeError(f"Refused: '{cmd[0]}' could not be started.") from exc
    except OSError as exc:
        raise AgeError(f"Refused: '{cmd[0]}' could not be started.") from exc

    if result.returncode != 0:
        raise AgeError(
            f"'{cmd[0]}' failed with exit code {result.returncode}. "
            "The tool's own message is not shown, because it can echo the key."
        )
    return result


def validate_recipient(recipient: str) -> str:
    """Check a recipient and return it stripped.

    A recipient that is not an age public key is refused before it reaches
    the command line.
    """
    candidate = (recipient or "").strip()
    if not candidate:
        raise AgeError("Refused: no age recipient was given.")
    if not RECIPIENT_PATTERN.match(candidate):
        raise AgeError(
            "Refused: the recipient is not an age public key. It must start with 'age1'."
        )
    return candidate


def is_plugin_identity_file(path: Path) -> bool:
    """True when the file already holds a plugin identity.

    The check looks for an `AGE-SECRET-KEY-1...` line. It never reads the
    value beyond the match, and the value is never returned or printed.
    """
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.strip().startswith("#"):
                    continue
                if IDENTITY_PATTERN.match(line.strip()):
                    return True
    except OSError as exc:
        raise AgeError(f"Refused: the identity file '{path.name}' could not be read.") from exc
    return False


def is_native_pq_identity_file(path: Path) -> bool:
    """True when the file holds a native post-quantum identity."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.strip().startswith("#"):
                    continue
                if PQ_IDENTITY_PATTERN.match(line.strip()):
                    return True
    except OSError as exc:
        raise AgeError(f"Refused: the identity file '{path.name}' could not be read.") from exc
    return False


def _plugin_path(age_executable: str) -> Path:
    """The `age-plugin-pq` next to the `age` binary."""
    candidate = Path(age_executable).parent / "age-plugin-pq.exe"
    if candidate.is_file():
        return candidate
    candidate = Path(age_executable).parent / "age-plugin-pq"
    if candidate.is_file():
        return candidate
    raise AgeError(
        "Refused: 'age-plugin-pq' was not found next to the age executable. "
        "A post-quantum identity cannot be used without it."
    )


@contextmanager
def prepared_identity(
    identity_path: Path,
    *,
    age_executable: str,
) -> Iterator[Path]:
    """Yield a path holding an identity `age -d -i` can use.

    A plugin identity is yielded unchanged and nothing is deleted. A native
    post-quantum identity is converted into a **private temporary plugin
    identity**, and that temporary file is deleted when the block ends -
    on success, on failure, and on an exception raised by the caller inside
    the block.

    **Why this is a context manager.** The previous shape returned the
    temporary path and left the deletion to the caller. Any error raised
    between the conversion and the caller's `finally` - creating the output
    directory, creating the output file - left the converted private key on
    disk permanently. Owning the lifecycle here means there is no window in
    which the caller can forget to clean up.

    The converted file is created inside a private directory that only this
    user can enter, so the private key is never readable by another user on
    the machine, not even for an instant.
    """
    if is_plugin_identity_file(identity_path):
        # Nothing was created, so nothing has to be deleted.
        yield identity_path
        return

    if not is_native_pq_identity_file(identity_path):
        raise AgeError(
            "Refused: the identity file does not hold an age identity. "
            "It must contain an 'AGE-SECRET-KEY-1...', an 'AGE-PLUGIN-PQ-1...' "
            "or an 'AGE-SECRET-KEY-PQ-...' line."
        )

    plugin = _plugin_path(age_executable)

    # The output path must NOT exist. `age-plugin-pq` refuses to overwrite an
    # existing file, so the temporary name is generated without creating it.
    # It lives in a private directory that only this user can enter, and the
    # conversion writes into that directory, so the private key is private
    # from the first byte it is written.
    workdir = private_directory("asala-age-identity-")
    converted = workdir / "identity.txt"
    try:
        _run(
            [
                str(plugin),
                "-identity",
                "-o",
                str(converted),
                str(identity_path),
            ],
            env=environment_with_path(str(Path(age_executable).parent)),
        )
        if not converted.is_file():
            raise AgeError(
                "Refused: the post-quantum identity conversion produced no file."
            )
        # Narrow the file to this user even after the tool wrote it.
        harden_windows_acl(converted, is_directory=False)
        yield converted
    finally:
        # Every exit path - success, failure, or an exception from the
        # caller - removes the converted private key.
        remove_quietly(workdir)


@dataclass(frozen=True)
class AgeResult:
    """What one age run produced."""

    output_path: Path
    #: True when the run was a decrypt, false when it was an encrypt.
    decrypted: bool


def encrypt_file(
    *,
    source: Path,
    output: Path,
    recipient: str,
    age_executable: str,
) -> AgeResult:
    """Encrypt one file to one recipient.

    The output is written to a temporary file and moved into place only when
    age succeeded, so a failed encryption never leaves a half-written
    artifact that could look complete.

    The temporary file holds ciphertext, but it is still narrowed to this
    user before anything is written into it, and it is removed on every exit
    path.
    """
    key = validate_recipient(recipient)

    output.parent.mkdir(parents=True, exist_ok=True)
    handle, raw_path = tempfile.mkstemp(
        prefix="asala-age-", suffix=".tmp", dir=str(output.parent)
    )
    os.close(handle)
    temporary = Path(raw_path)
    # Narrow the file to this user before anything is written into it.
    restrict_unix(temporary, FILE_MODE)
    harden_windows_acl(temporary, is_directory=False)
    try:
        _run(
            [
                age_executable,
                "--encrypt",
                "--recipient",
                key,
                "--output",
                str(temporary),
                str(source),
            ],
            env=environment_with_path(str(Path(age_executable).parent)),
        )
        temporary.replace(output)
    except Exception:
        remove_quietly(temporary)
        raise

    return AgeResult(output_path=output, decrypted=False)


def decrypt_file(
    *,
    source: Path,
    output: Path,
    identity_path: Path,
    age_executable: str,
) -> AgeResult:
    """Decrypt one artifact with an identity file.

    The plaintext is written to a temporary file and moved into place only
    when age succeeded, so a failed decryption never leaves a partial
    plaintext file that could be mistaken for a valid dump.

    The temporary file is private to this user from the moment it is
    created, and it is deleted on every exit path. Any converted identity is
    owned by `prepared_identity`, which removes it when this function
    returns or raises.
    """
    with prepared_identity(identity_path, age_executable=age_executable) as prepared:
        output.parent.mkdir(parents=True, exist_ok=True)
        handle, raw_path = tempfile.mkstemp(
            prefix="asala-age-", suffix=".tmp", dir=str(output.parent)
        )
        os.close(handle)
        temporary = Path(raw_path)
        # Narrow the file to this user before anything is written into it.
        restrict_unix(temporary, FILE_MODE)
        harden_windows_acl(temporary, is_directory=False)
        try:
            _run(
                [
                    age_executable,
                    "--decrypt",
                    "--identity",
                    str(prepared),
                    "--output",
                    str(temporary),
                    str(source),
                ],
                env=environment_with_path(str(Path(age_executable).parent)),
            )
            temporary.replace(output)
        except Exception:
            remove_quietly(temporary)
            raise

    return AgeResult(output_path=output, decrypted=True)
