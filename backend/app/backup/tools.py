"""The external programs a backup needs, and where they are.

The backup pipeline shells out to three programs: `pg_dump`, `pg_restore`
and `age`. All three are looked up the same way, and all three fail with one
clear message when they are missing, so an operator knows exactly what to
install.

**Why the paths are configurable.** On a developer machine the PostgreSQL
client tools and the `age` CLI are often not on `PATH` - on Windows they
land in a version-specific directory, and `age` is usually installed per
user. The setting lets the operator give an absolute path. The lookup order
is:

1. the configured path, when it is set and the file is there;
2. the discovered client, honouring an optional version pin;
3. `PATH`, via `shutil.which`.

There is no third fallback and no guess. A missing program is a refusal, not
a warning.

**Why there is a version pin.** A machine can have several PostgreSQL
clients installed side by side, and "the newest one" is not necessarily the
one that matches the server the operator is backing up. `ASALA_BACKUP_PG_CLIENT_VERSION`
lets the operator name the major version they want - `16` - which is what an
operator actually remembers. Without it the newest installed client wins,
which is the historical behaviour and is unchanged.

**A pin is a refusal, never a fallback.** If the pinned version is not
installed, the tool is not found and the run is refused. Silently using a
different version would defeat the point of pinning, so it must not happen.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path


class ExecutableMissing(RuntimeError):
    """A required external program is not available.

    The message names the program and says how to point at it. It never
    contains a path that could hold a secret, and the program name is not a
    secret.
    """


@dataclass(frozen=True)
class ToolPaths:
    """The resolved paths of the three external programs."""

    pg_dump: str
    pg_restore: str
    age: str


def _resolve(
    name: str,
    configured: str | None,
    *,
    discover=None,
    pinned: bool = False,
) -> str:
    """Find one executable, or refuse with a clear message.

    The order is: the configured path, then the discoverer (a convenience
    lookup for the places these tools are usually installed), then PATH.
    There is no guessing beyond that, and a missing program is a refusal.

    `pinned` says that a version was demanded. When it is set, the PATH
    fallback is **not** used if the discovery found nothing: the whole
    point of a pin is that this exact version is used, so silently running
    a different client found on PATH would defeat it. On a machine where
    several PostgreSQL versions are installed - or where the pinned version
    is simply absent while some other version is on PATH - the run is
    refused instead.
    """
    if configured and configured.strip():
        candidate = configured.strip()
        if Path(candidate).is_file():
            return candidate
        raise ExecutableMissing(
            f"Refused: the configured path for '{name}' does not exist. "
            f"Check the setting that points at {name}."
        )

    if discover is not None:
        found = discover()
        if found:
            return found

    if not pinned:
        found = shutil.which(name)
        if found:
            return found

    if pinned:
        raise ExecutableMissing(
            f"Refused: '{name}' was not found in the pinned version. The "
            f"pinned PostgreSQL client version is required so that a backup "
            f"and its restore use the same client. Install that version, or "
            f"clear the version pin."
        )

    raise ExecutableMissing(
        f"Refused: '{name}' was not found. It is required to create or restore a backup. "
        f"Install it and make sure it is on PATH, or set the absolute path in the "
        f"corresponding ASALA_BACKUP_*_BIN setting."
    )


def resolve_tools(
    *,
    pg_dump_bin: str | None = None,
    pg_restore_bin: str | None = None,
    age_bin: str | None = None,
    pg_client_version: str | None = None,
    windows: bool | None = None,
) -> ToolPaths:
    """Resolve all three programs. Raises `ExecutableMissing` if any is absent.

    `pg_client_version` pins both PostgreSQL client tools to one major
    version. It applies to `pg_dump` and `pg_restore` together: a backup
    taken with `pg_dump` 16 and restored with `pg_restore` 18 would pass the
    version-compatibility check but would still surprise the operator, so
    pinning both removes that whole class of problem.

    An explicitly configured path always wins over the pin. The pin changes
    the fallback order, it does not override a deliberate choice.

    `windows` overrides the platform detection for the client discovery and
    exists so the Windows branch can be exercised on any host.
    """
    pinned = bool(pg_client_version and str(pg_client_version).strip())
    return ToolPaths(
        pg_dump=_resolve(
            "pg_dump",
            pg_dump_bin,
            pinned=pinned,
            discover=lambda: find_postgres_tool(
                "pg_dump", version=pg_client_version, windows=windows
            ),
        ),
        pg_restore=_resolve(
            "pg_restore",
            pg_restore_bin,
            pinned=pinned,
            discover=lambda: find_postgres_tool(
                "pg_restore", version=pg_client_version, windows=windows
            ),
        ),
        age=_resolve("age", age_bin),
    )


def default_age_bin() -> str | None:
    """The `age` executable found on PATH, or None.

    This is a convenience for the operator: on Windows the WinGet install
    puts the binary in a per-user directory that the login shell's PATH
    knows about but a fresh process may not.
    """
    return shutil.which("age")


def version_key(version: str) -> tuple[int, ...]:
    """The sort key for a PostgreSQL version directory name.

    The comparison is numeric, component by component, so `18.10` sorts
    **above** `18.4`. A textual sort would put `18.4` above `18.10` and
    would then pick the wrong client.

    A directory name that is not a version at all - `PostgreSQL\\dev`, for
    instance - is not a version and is not sorted. The caller skips it.
    """
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def parse_version_text(text: str) -> tuple[int, ...] | None:
    """Parse a PostgreSQL version directory name, or `None` if it is not one.

    `16`, `16.2` and `16.2.1` are versions. `dev`, `""`, `16.x` and `16beta`
    are not, and are reported as `None` rather than guessed at.
    """
    if not text:
        return None
    parts = text.split(".")
    if not parts or any(not part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def _version_dir_matches(directory_name: str, wanted: tuple[int, ...]) -> bool:
    """True when an installed directory is the pinned major version.

    The pin names a **major** version - `16` - so `PostgreSQL\\16.2` also
    satisfies a pin of `16`, because that is the same major release line.
    A directory that is not a version never matches.
    """
    installed = parse_version_text(directory_name)
    if installed is None or not installed:
        return False
    return installed[0] == wanted[0]


def _running_on_windows() -> bool:
    """True when this process is running on Windows.

    **Why this is a function and not a bare `os.name` check.** The Windows
    discovery branch is the part of this module that needs the most care, so
    it has to be testable on every platform. Faking the platform by
    assigning to `os.name` does not work: `pathlib.Path` reads `os.name`
    when it is instantiated and would then try to build a `WindowsPath`,
    which cannot exist on a POSIX host. The platform is therefore selected
    through an explicit, overridable predicate, and the tests drive that
    predicate instead of the global `os` module.
    """
    return os.name == "nt"


def find_postgres_tool(
    name: str,
    *,
    version: str | None = None,
    windows: bool | None = None,
) -> str | None:
    """Find a PostgreSQL client tool, optionally pinned to a version.

    PostgreSQL installs its client tools into a version-specific directory
    that is usually not on `PATH`. The installed copies are looked for under
    the standard Windows install root.

    **Without a pin** (the default, and the historical behaviour) the newest
    installed version wins. The newest installed client is not necessarily
    the client that matches the server, which is why the pin exists.

    **With a pin** - `version="16"` - only the matching installation is
    considered. If that version is not installed the result is `None`, which
    the caller turns into a refusal. It is **never** a silent fallback to a
    different version: a fallback would defeat the entire point of pinning,
    because the operator would believe they had pinned the client and would
    not have.

    **On POSIX** there is no version directory to scan - the client comes
    from `PATH` or the package manager - so a pin there is honoured only if
    the resolved client actually reports that version. If it does not, the
    pin is a refusal rather than a warning, so the pin means the same thing
    on both platforms and never becomes a silent no-op.

    This is a convenience lookup only. It never guesses a path that does not
    exist, and it is only used when the operator has not configured an
    explicit path.

    `windows` overrides the platform detection. It exists so the Windows
    discovery branch can be exercised on any host; when it is `None` the
    real platform decides.
    """
    wanted: tuple[int, ...] | None = None
    if version is not None and str(version).strip():
        wanted = parse_version_text(str(version).strip())
        if wanted is None:
            # An unparseable pin is a refusal, not "no pin". Silently
            # ignoring it would run an arbitrary client.
            return None

    on_windows = _running_on_windows() if windows is None else windows
    if not on_windows:
        # POSIX: the client comes from PATH, so there is nothing to scan.
        resolved = shutil.which(name)
        if resolved is None:
            return None
        if wanted is None:
            return resolved
        return resolved if _posix_client_matches_version(resolved, wanted) else None

    found: list[Path] = []
    for version_dir, bin_dir in _windows_client_locations():
        if wanted is not None and not _version_dir_matches(version_dir, wanted):
            continue
        candidate = bin_dir / f"{name}.exe"
        if candidate.is_file():
            found.append(candidate)

    if not found:
        if wanted is not None:
            # A pinned version was not installed. There is no fallback to
            # PATH: the whole point of the pin is that this exact version is
            # used, and a different client is not this version.
            return None
        return shutil.which(name)

    newest = max(found, key=lambda path: version_key(_client_version_label(path)))
    return str(newest)


def _windows_client_locations() -> list[tuple[str, Path]]:
    """Every place a versioned Windows PostgreSQL client may be installed.

    Each entry is a `(version label, bin directory)` pair.

    **The Windows installer layout.** The EnterpriseDB installer puts a
    client in `<ProgramFiles>\\PostgreSQL\\<version>\\bin`, so the version is
    read from the directory name.

    **The Chocolatey layout.** The `psql<major>` Chocolatey package installs
    to `<ProgramData>\\chocolatey\\lib\\psql<major>\\tools` and its install
    script **flattens** the client executables out of the archive's
    `pgsql\\bin` directory into that `tools` directory. There is therefore
    no version directory anywhere near the binaries - the only thing that
    identifies the version is the **package directory name**, `psql16`.

    Both layouts are searched. The Chocolatey one matters in practice: the
    CI job installs the pinned client with Chocolatey, and a discovery that
    only understood the installer layout would find nothing there and
    refuse a client that is present and correct.
    """
    locations: list[tuple[str, Path]] = []

    roots = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    ]
    for root in roots:
        postgres_dir = root / "PostgreSQL"
        if not postgres_dir.is_dir():
            continue
        for version_dir in postgres_dir.iterdir():
            locations.append((version_dir.name, version_dir / "bin"))

    program_data = os.environ.get("ProgramData", r"C:\ProgramData")
    chocolatey_lib = Path(program_data) / "chocolatey" / "lib"
    if chocolatey_lib.is_dir():
        for package_dir in chocolatey_lib.iterdir():
            # The package is named `psql16`; the version is the digits.
            label = package_dir.name
            if not label.lower().startswith("psql"):
                continue
            version = label[4:]
            if not version.isdigit():
                continue
            locations.append((version, package_dir / "tools"))

    return locations


def _client_version_label(executable: Path) -> str:
    """The version label of a discovered client executable."""
    parent = executable.parent
    # The installer layout: <ProgramFiles>\\PostgreSQL\\<version>\\bin.
    if parent.parent.name.lower() == "postgresql":
        return parent.parent.name
    # The Chocolatey layout: ...\\chocolatey\\lib\\psql<major>\\tools.
    if parent.name.lower() == "tools":
        return parent.parent.name[4:]
    return parent.parent.name


def _posix_client_matches_version(executable: str, wanted: tuple[int, ...]) -> bool:
    """True when the client at `executable` reports the pinned major version.

    On POSIX the client is taken from `PATH`, so the only way to know its
    version is to ask it. A client that cannot be asked, or whose version
    cannot be parsed, does **not** satisfy the pin: a pin that cannot be
    verified must not be silently ignored.
    """
    from app.backup.pgversion import tool_version

    try:
        reported = tool_version(executable)
    except Exception:
        return False
    return bool(reported.numbers) and reported.numbers[0] == wanted[0]


def resolve_age_executable(configured: str | None = None) -> str:
    """Resolve the `age` executable, raising `ExecutableMissing` if absent."""
    return _resolve("age", configured)


def environment_with_path(extra: str | None) -> dict[str, str]:
    """A copy of the environment with `extra` prepended to PATH.

    Used so that a resolved executable directory is usable by its own helper
    programs - `age` needs `age-plugin-pq` on PATH when a plugin identity is
    used.
    """
    env = dict(os.environ)
    if extra:
        env["PATH"] = extra + os.pathsep + env.get("PATH", "")
    return env


def merged_environment(*, extra: dict[str, str] | None = None) -> dict[str, str]:
    """A copy of the current environment with `extra` applied on top.

    This is what a command-line tool needs when it must be told about
    something through the environment - for example `PGPASSFILE`, which
    tells libpq where to find a password file.

    **The inherited environment is never discarded.** `PATH` is needed to
    find the tool's own helper programs, and on Windows `SYSTEMROOT` is
    needed for the runtime to load its DLLs at all: a child process started
    with an environment that lacks it fails in a way that has nothing to do
    with the command being run. Replacing the environment with only the
    additions would therefore break the tool on Windows.

    The `extra` values win over the inherited ones, so a caller can override
    a variable deliberately.
    """
    env = dict(os.environ)
    if extra:
        env.update({key: str(value) for key, value in extra.items()})
    return env
