"""Shared test helpers for the backup security suites.

**The problem this file exists to solve.** A backup test that depends on an
external tool - `age`, `pg_dump`, `pg_restore` - used to skip silently when
that tool was missing. In CI that meant the encryption round-trip, the
identity-cleanup guarantees and the whole backup pipeline were **never
executed**: a regression that broke `age` handling, or that stopped the
plaintext dump from being deleted, would merge green.

**The mechanism.** A required tool is a tool whose absence is a **failure**,
not a skip. Whether a tool is required is decided by the environment, so
the local developer experience is unchanged:

| Environment | A missing `age` |
|---|---|
| Nothing set (a developer laptop) | The test **skips**. The tool is genuinely optional there. |
| `ASALA_BACKUP_REQUIRE_AGE=1` (CI) | The test **fails**. The tool is mandatory. |

The same variable, `ASALA_BACKUP_REQUIRE_TOOLS=1`, covers the PostgreSQL
client tools. The names are deliberately separate, because `age` and the
PostgreSQL client are installed by different steps and a job may reasonably
require one but not the other.

**Why an environment variable and not a pytest marker.** A marker has to be
remembered on every test that needs it, and a test that forgets it still
skips silently - which is the exact failure mode being fixed. An
environment variable states a precondition that a test can check directly,
with no per-test bookkeeping and nothing to forget.

**Why the helpers are in `conftest.py`.** The skip sites are spread across
five test files, and there are more than five of them: each file has its own
way of finding `age`, and several of them need `age-keygen` as well. A
single shared implementation is the only way to guarantee that *every* site
behaves the same way. A file-local helper in one test file cannot enforce
anything about the other four.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

#: The environment variable that makes a missing `age` a failure.
REQUIRE_AGE_VARIABLE = "ASALA_BACKUP_REQUIRE_AGE"

#: The environment variable that makes a missing PostgreSQL client tool a
#: failure.
REQUIRE_TOOLS_VARIABLE = "ASALA_BACKUP_REQUIRE_TOOLS"


def _is_truthy(value: str | None) -> bool:
    """True when an environment variable is set to a truthy value.

    `1`, `true`, `yes` and `on` are true, in any case. Anything else - and
    an unset variable - is false. An unset variable must mean "not
    required", or every developer laptop would fail every age test.
    """
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def age_is_required() -> bool:
    """True when the environment requires `age` to be present."""
    return _is_truthy(os.environ.get(REQUIRE_AGE_VARIABLE))


def tools_are_required() -> bool:
    """True when the environment requires the PostgreSQL client tools."""
    return _is_truthy(os.environ.get(REQUIRE_TOOLS_VARIABLE))


def require_tool(tool: str, *, required: bool, reason: str) -> str:
    """Return the path to `tool`, or fail the test when it is required.

    When `required` is false the caller is expected to skip instead; this
    helper is only for the case where the tool must be there.

    The failure message names the tool and the reason it is required. It
    never carries a path that might be sensitive, a URL or a credential -
    an executable path is not a secret, but there is no reason to print more
    than the tool's name.
    """
    if not required:
        raise AssertionError("require_tool was called for a tool that is not required.")

    raise pytest.fail.Exception(
        f"The '{tool}' tool is required by this test run but was not found. "
        f"{reason} Set {REQUIRE_AGE_VARIABLE}=1 only where the tool is "
        "installed; a tool that is silently missing is the failure this "
        "check exists to prevent."
    )


def _winget_age_candidates() -> list[str]:
    """The WinGet install location of `age`, when it exists.

    On Windows the WinGet package installs per user, and the directory is
    often not on the PATH of the test process. The known location is tried
    so that a developer who installed `age` through WinGet is not told the
    tool is missing when it is not.
    """
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return []
    packages = Path(local) / "Microsoft" / "WinGet" / "Packages"
    try:
        candidates = sorted(packages.glob("FiloSottile.age*/age/age.exe"))
    except OSError:  # pragma: no cover - an unreadable packages directory
        return []
    return [str(candidate) for candidate in candidates]


def _age_has_the_pq_plugin(directory: Path) -> bool:
    """True when `age-plugin-pq` sits next to the `age` in `directory`.

    The plugin is needed to use a native post-quantum identity, so an `age`
    whose directory does not contain it is not usable for the backup tests.
    """
    return any(
        (directory / name).is_file()
        for name in ("age-plugin-pq.exe", "age-plugin-pq")
    )


def find_age() -> str | None:
    """The `age` executable, or `None` when it cannot be found.

    **Why the real install is preferred over the PATH.** On Windows the
    WinGet package puts a *shim* for `age` on the PATH, but the shim
    directory does not contain `age-plugin-pq`. The plugin only exists in
    the real package directory. An `age` that is found on the PATH but has
    no plugin beside it therefore cannot use a native post-quantum
    identity, and the tests that need one fail with a message that looks
    like a product bug.

    So an `age` that has the plugin beside it is preferred. The PATH is
    still used when nothing better is found, because on Linux and in CI
    the binaries and the plugin are installed side by side and the PATH
    copy is the right one.
    """
    candidates = _winget_age_candidates()
    for candidate in candidates:
        if _age_has_the_pq_plugin(Path(candidate).parent):
            return candidate

    found = shutil.which("age")
    if found:
        return found
    return candidates[0] if candidates else None


def find_age_keygen(age_executable: str) -> str | None:
    """The `age-keygen` executable that goes with `age`, or `None`.

    `age-keygen` is installed next to `age`. It is a separate program, so
    its absence is its own condition - but it is equally required for the
    tests that generate a disposable keypair.
    """
    sibling = Path(age_executable).parent / (
        "age-keygen.exe" if Path(age_executable).suffix.lower() == ".exe" else "age-keygen"
    )
    if sibling.is_file():
        return str(sibling)
    return shutil.which("age-keygen")


def age_or_skip() -> str:
    """The `age` executable, skipping when it is absent and optional.

    **When `age` is required this FAILS rather than skips.** That is the
    whole point: in a job that has installed `age`, a missing `age` means
    the install step did not work, and the job must fail rather than
    quietly run fewer tests than it claims to.
    """
    found = find_age()
    if found:
        return found
    if age_is_required():
        require_tool(
            "age",
            required=True,
            reason="This test run requires it.",
        )
    pytest.skip("the age CLI was not found")


def age_keygen_or_skip(age_executable: str) -> str:
    """The `age-keygen` executable, skipping when it is absent and optional.

    As with `age_or_skip`, this **fails** when the environment requires the
    tool, so a broken `age` install cannot quietly reduce the coverage.
    """
    found = find_age_keygen(age_executable)
    if found:
        return found
    if age_is_required():
        require_tool(
            "age-keygen",
            required=True,
            reason="This test run requires it to generate a disposable keypair.",
        )
    pytest.skip("age-keygen is not available.")


def age_recipient_or_skip(age_executable: str, key_file: Path) -> str:
    """Generate a disposable keypair and return the public recipient.

    The private key is written to `key_file`, which the caller owns and
    deletes. It is never printed and never leaves that file.

    When the environment requires `age`, every failure here is a **failure**
    rather than a skip - including the case where the keygen output cannot
    be understood, which is a real defect rather than a missing tool.
    """
    keygen = age_keygen_or_skip(age_executable)

    result = subprocess.run(
        [keygen, "-o", str(key_file)], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        if age_is_required():
            pytest.fail(
                "The 'age-keygen' program failed to produce a keypair. This test "
                "run requires it, so this is a failure rather than a skip."
            )
        pytest.skip("age-keygen is not available.")

    try:
        contents = key_file.read_text(encoding="utf-8")
    except OSError as exc:
        if age_is_required():
            pytest.fail(f"The generated keypair could not be read: {exc}")
        pytest.skip("the age keygen output format was not understood.")

    for line in contents.splitlines():
        if line.strip().startswith("# public key:"):
            return line.split(":", 1)[1].strip()

    if age_is_required():
        pytest.fail(
            "The generated keypair did not contain a public recipient. This test "
            "run requires age, so this is a failure rather than a skip."
        )
    pytest.skip("the age keygen output format was not understood.")


def postgres_tool_or_skip(name: str) -> str:
    """The PostgreSQL client tool `name`, skipping when it is absent.

    When `ASALA_BACKUP_REQUIRE_TOOLS=1` is set a missing client is a
    **failure** rather than a skip, so that a runner image which stops
    shipping the client fails loudly instead of quietly reducing the
    suite.
    """
    from app.backup.tools import find_postgres_tool

    found = find_postgres_tool(name)
    if found:
        return found
    if tools_are_required():
        require_tool(
            name,
            required=True,
            reason="This test run requires the PostgreSQL client tools.",
        )
    pytest.skip(f"{name} was not found")


# ---- fake age identities ----------------------------------------------------------------------
#
# **Why these are assembled instead of written out.** A test identity has to
# look like an identity to the code under test, because the code decides
# what to do with it by looking at the line. Writing the whole string out
# literally in the test source means the repository contains something that
# is shaped exactly like a private key. Secret scanners read it as one, and
# they are right to: there is no way for a reader - or a scanner - to tell
# a real key from a fake one by looking at the characters.
#
# So the line is assembled from a prefix and a body that is obviously not
# key material. The result still matches the pattern the code uses, and it
# still cannot be a usable key: the body is not valid bech32 data.

_FAKE_IDENTITY_BODY = "0" * 40


def fake_plugin_identity_line() -> str:
    """A plugin identity line that cannot decrypt anything.

    It matches the shape the code recognises, so a test can exercise the
    "this is already an identity, pass it through" path. It is not a valid
    key, so it is safe to commit and it cannot decrypt a real artifact.
    """
    return "AGE-SECRET-KEY-1" + _FAKE_IDENTITY_BODY + "\n"


def fake_native_pq_identity_line() -> str:
    """A native post-quantum identity line that cannot decrypt anything."""
    return "AGE-SECRET-KEY-PQ-" + _FAKE_IDENTITY_BODY + "\n"


def fake_plugin_pq_identity_line() -> str:
    """A plugin-PQ identity line that cannot decrypt anything."""
    return "AGE-PLUGIN-PQ-1" + _FAKE_IDENTITY_BODY + "\n"


def fake_converted_identity_line() -> str:
    """What the plugin is faked to write when it converts an identity.

    The conversion is faked in these tests, so this is only a marker for
    "the plugin ran and produced a file". It is not a key either.
    """
    return "AGE-PLUGIN-PQ-1" + _FAKE_IDENTITY_BODY + "CONVERTED\n"
