"""The PostgreSQL client version, and the dump/restore compatibility rule.

A dump taken by one `pg_dump` can only be restored by a `pg_restore` from
**the same version or newer**. An older `pg_restore` refuses the newer
archive format, and the refusal happens after the operator has already
provisioned a target and believed the restore would work. Checking it up
front turns a late, confusing failure into an immediate, clear one.

**The policy is the documented one.** `docs/BACKUP_OPERATIONS.md` section 8
lists the restore prerequisites: "`pg_restore` from a `pg_dump` version **the
same as or newer** than the one recorded in the manifest."

**The check is never skipped.** If the local version cannot be determined,
or cannot be parsed, the restore is refused rather than attempted on a
guess. A version check that silently passes when it cannot run is not a
check.

The version string comes from `pg_restore --version`, which prints one of:

```
pg_restore (PostgreSQL) 18.4
pg_dump (PostgreSQL) 16.2 (Debian 16.2-1.pgdg120+1)
pg_dump (PostgreSQL) 9.6.24
```

Only the leading numeric version is significant. The distribution suffix and
the build metadata are ignored, because they describe the packaging, not
the archive format.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

#: The version in a `pg_dump --version` string. The program name, the
#: product name and the version number are required; anything after the
#: version number is a distribution suffix and is ignored.
VERSION_PATTERN = re.compile(
    r"^pg_(?:dump|restore)\s+\(PostgreSQL\)\s+(\d+(?:\.\d+)*)"
)


class VersionError(RuntimeError):
    """A PostgreSQL client version could not be determined or parsed.

    The message names the problem. It never carries a database URL, a
    password, a key or any other secret: a version string is not one.
    """


@dataclass(frozen=True)
class ClientVersion:
    """One PostgreSQL client version.

    The version is kept as a tuple of integers, so `18.4` is `(18, 4)` and
    compares correctly against `18.10`, which it does not as text.
    """

    #: The version numbers, most significant first: `(18, 4)`.
    numbers: tuple[int, ...]

    #: The version exactly as the tool printed it.
    raw: str

    @property
    def text(self) -> str:
        """The version as a dotted string: `18.4`."""
        return ".".join(str(part) for part in self.numbers)

    def __str__(self) -> str:
        return self.text

    def is_same_or_newer_than(self, other: "ClientVersion") -> bool:
        """True when this version is the same as `other`, or newer.

        The comparison is numeric and component by component. A missing
        component counts as zero, so `18` is the same as `18.0`.
        """
        left = list(self.numbers)
        right = list(other.numbers)
        length = max(len(left), len(right))
        left.extend([0] * (length - len(left)))
        right.extend([0] * (length - len(right)))
        return tuple(left) >= tuple(right)


def parse_version(output: str) -> ClientVersion:
    """Parse the output of `pg_dump --version` or `pg_restore --version`.

    Raises `VersionError` when the output is empty, unreadable, or is not a
    version line this module understands. The check is never skipped, so an
    unparseable version is a refusal rather than a pass.
    """
    if not output or not output.strip():
        raise VersionError("The version output was empty.")

    # The tool prints one line. Only the first line is considered, so a
    # warning printed after it cannot be mistaken for the version.
    line = output.strip().splitlines()[0].strip()

    match = VERSION_PATTERN.match(line)
    if not match:
        raise VersionError("The version output was not understood.")

    parts = match.group(1).split(".")
    try:
        numbers = tuple(int(part) for part in parts)
    except ValueError as exc:  # pragma: no cover - the pattern guarantees digits
        raise VersionError("The version output was not understood.") from exc

    if not numbers or any(part < 0 for part in numbers):
        raise VersionError("The version output was not understood.")

    return ClientVersion(numbers=numbers, raw=line)


def tool_version(executable: str) -> ClientVersion:
    """Ask a PostgreSQL client tool for its version.

    Raises `VersionError` when the tool cannot be started, exits with a
    failure, or prints something that is not a version.
    """
    try:
        result = subprocess.run(
            [executable, "--version"], capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise VersionError(
            "The PostgreSQL client tool could not be started."
        ) from exc

    if result.returncode != 0:
        raise VersionError("The PostgreSQL client tool did not report a version.")

    return parse_version(result.stdout or result.stderr or "")


def check_restore_compatible(
    *, dump_version: ClientVersion, restore_version: ClientVersion
) -> None:
    """Refuse a restore whose `pg_restore` is older than the `pg_dump`.

    The documented rule is "the same as or newer". A `pg_restore` that is
    older cannot read the archive, so the restore is refused before it
    starts.

    Raises `VersionError` with a message that names both versions. Neither
    version is a secret.
    """
    if not restore_version.is_same_or_newer_than(dump_version):
        raise VersionError(
            f"The local 'pg_restore' is version {restore_version.text}, which is "
            f"older than the {dump_version.text} 'pg_dump' that took the backup. "
            "A dump can only be restored by the same version or newer."
        )
