"""R-14 — the PostgreSQL client version pin.

These tests need no database and no PostgreSQL installation. They build a
fake set of installed clients in a temporary directory and point the
discovery at it.

**What is being proved:**

* the default behaviour is unchanged — the newest installed client wins;
* a pin selects that version;
* a pin that is not installed is a **refusal**, never a fallback;
* the version comparison is numeric, so `18.10` beats `18.4`;
* a configured path still wins over the pin;
* the pin applies to both `pg_dump` and `pg_restore`.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

import app.backup.tools as tools_module
from app.backup.tools import (
    ExecutableMissing,
    find_postgres_tool,
    parse_version_text,
    resolve_tools,
    version_key,
)


# ---- the version key -------------------------------------------------------------------------------


def test_the_version_key_is_numeric():
    """`18.10` sorts ABOVE `18.4`.

    A textual sort would put `18.4` above `18.10`, because "4" > "1" as
    characters. The comparison must be numeric, component by component.
    """
    assert version_key("18.10") > version_key("18.4")
    assert version_key("16.2") > version_key("16.1")
    assert version_key("9.6") < version_key("10.0")


def test_the_version_key_ignores_non_numeric_pieces():
    """A non-numeric piece contributes nothing rather than crashing."""
    assert version_key("16.beta") == (16,)
    assert version_key("16") == (16,)


def test_a_non_numeric_directory_name_is_not_a_version():
    """`PostgreSQL\\dev` is not a version and is reported as such."""
    assert parse_version_text("dev") is None
    assert parse_version_text("") is None
    assert parse_version_text("16.x") is None
    assert parse_version_text("16beta") is None
    assert parse_version_text("16") == (16,)
    assert parse_version_text("16.2") == (16, 2)


# ---- a fake installed client set -------------------------------------------------------------------


def _make_installs(root: Path, versions: list[str], tools: list[str] = ("pg_dump", "pg_restore")) -> None:
    """Create a fake `<root>/PostgreSQL/<version>/bin/<tool>.exe` layout."""
    for version in versions:
        bin_dir = root / "PostgreSQL" / version / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        for tool in tools:
            (bin_dir / f"{tool}.exe").write_text("fake", encoding="utf-8")


@pytest.fixture
def fake_installs(tmp_path, monkeypatch):
    """Point the Windows discovery at a temporary directory of fake installs.

    `ProgramData` is redirected as well, because the discovery also looks
    at the Chocolatey layout under `<ProgramData>\\chocolatey\\lib`. Without
    this, a machine that really has `psql16` installed - which is exactly
    the CI runner - would leak a real client into a test that is about a
    fake one, and the test would pass or fail for the wrong reason.
    """
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "no-x86"))
    monkeypatch.setenv("ProgramData", str(tmp_path / "no-program-data"))
    return tmp_path


def _make_chocolatey_install(root: Path, major: str, tools=("pg_dump", "pg_restore")) -> Path:
    """Create a fake Chocolatey `psql<major>` client layout.

    The Chocolatey package flattens the client executables out of the
    archive's `pgsql\\bin` directory into its `tools` directory, so there
    is no version directory: the package directory name is the only thing
    that says which major version it is.
    """
    tools_dir = root / "chocolatey" / "lib" / f"psql{major}" / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    for tool in tools:
        (tools_dir / f"{tool}.exe").write_text("fake", encoding="utf-8")
    return tools_dir


@pytest.fixture
def fake_age(tmp_path):
    """A fake `age` executable, so `resolve_tools` can resolve all three."""
    age = tmp_path / "age.exe"
    age.write_text("fake", encoding="utf-8")
    return str(age)


# ---- the default behaviour is unchanged --------------------------------------------------------------


def test_no_pin_keeps_the_newest_version(fake_installs, monkeypatch):
    """Backward compatibility: with no pin, the newest installed client wins."""
    _make_installs(fake_installs, ["16", "17", "18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    resolved = find_postgres_tool("pg_dump")

    assert resolved is not None
    assert "PostgreSQL" in resolved
    assert "18" in Path(resolved).parent.parent.name


def test_no_pin_still_finds_a_single_install(fake_installs, monkeypatch):
    """The ordinary single-install case still works."""
    _make_installs(fake_installs, ["18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    resolved = find_postgres_tool("pg_restore")

    assert resolved is not None
    assert Path(resolved).parent.parent.name == "18"


def test_no_pin_keeps_the_newest_across_two_roots(fake_installs, monkeypatch):
    """The x86 root is scanned too, and the newest across both roots wins."""
    _make_installs(fake_installs, ["16"])
    _make_installs(fake_installs / "x86", ["19"])
    monkeypatch.setenv("ProgramFiles(x86)", str(fake_installs / "x86"))
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    resolved = find_postgres_tool("pg_dump")

    assert resolved is not None
    assert Path(resolved).parent.parent.name == "19"


# ---- the pin selects that version --------------------------------------------------------------------


def test_a_pinned_version_selects_that_version(fake_installs, monkeypatch):
    """With 16 and 18 present, the pin picks 16 - not the newest."""
    _make_installs(fake_installs, ["16", "18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    resolved = find_postgres_tool("pg_dump", version="16")

    assert resolved is not None
    assert Path(resolved).parent.parent.name == "16"


def test_a_pinned_version_selects_a_patch_release_of_the_same_major(fake_installs, monkeypatch):
    """A pin names a MAJOR version, so `16.2` satisfies a pin of `16`."""
    _make_installs(fake_installs, ["16.2", "18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    resolved = find_postgres_tool("pg_dump", version="16")

    assert resolved is not None
    assert Path(resolved).parent.parent.name == "16.2"


def test_a_pinned_version_that_is_not_installed_is_refused(fake_installs, monkeypatch):
    """The result is None - NEVER a fallback to another version."""
    _make_installs(fake_installs, ["16", "18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    assert find_postgres_tool("pg_dump", version="17") is None


def test_a_pinned_version_does_not_fall_back_to_path(fake_installs, monkeypatch):
    """With a pin and no matching install, PATH is not used as a fallback."""
    _make_installs(fake_installs, ["18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    # A `pg_dump` on PATH would satisfy an unpinned lookup. With a pin it
    # must not, because it is not the pinned version.
    fake_bin = fake_installs / "path-bin"
    fake_bin.mkdir()
    (fake_bin / "pg_dump.exe").write_text("fake", encoding="utf-8")
    monkeypatch.setenv("PATH", str(fake_bin) + os.pathsep + os.environ.get("PATH", ""))

    assert find_postgres_tool("pg_dump", version="16") is None


def test_an_unparseable_pin_is_a_refusal(fake_installs, monkeypatch):
    """A pin that is not a version refuses; it is not treated as 'no pin'."""
    _make_installs(fake_installs, ["18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    assert find_postgres_tool("pg_dump", version="not-a-version") is None
    assert find_postgres_tool("pg_dump", version="16.x") is None


def test_a_blank_pin_is_the_same_as_no_pin(fake_installs, monkeypatch):
    """An empty or whitespace pin does not refuse anything."""
    _make_installs(fake_installs, ["16", "18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    resolved = find_postgres_tool("pg_dump", version="   ")

    assert resolved is not None
    assert Path(resolved).parent.parent.name == "18"


def test_a_non_numeric_directory_does_not_crash_the_scan(fake_installs, monkeypatch):
    """A stray `PostgreSQL\\dev` directory is skipped, not fatal."""
    _make_installs(fake_installs, ["18"])
    dev_bin = fake_installs / "PostgreSQL" / "dev" / "bin"
    dev_bin.mkdir(parents=True)
    (dev_bin / "pg_dump.exe").write_text("fake", encoding="utf-8")
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    resolved = find_postgres_tool("pg_dump")

    assert resolved is not None
    assert Path(resolved).parent.parent.name == "18"


def test_a_pinned_version_ignores_the_non_numeric_directory(fake_installs, monkeypatch):
    """The stray `dev` directory never satisfies a pin either."""
    _make_installs(fake_installs, ["18"])
    dev_bin = fake_installs / "PostgreSQL" / "dev" / "bin"
    dev_bin.mkdir(parents=True)
    (dev_bin / "pg_dump.exe").write_text("fake", encoding="utf-8")
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    assert find_postgres_tool("pg_dump", version="16") is None


# ---- the configured path still wins -------------------------------------------------------------------


def test_the_configured_path_still_wins_over_the_pin(tmp_path, monkeypatch, fake_age):
    """An explicit `ASALA_BACKUP_PG_DUMP_BIN` is used as-is.

    The pin is a fallback-ORDER change, not an override. A deliberately
    configured path always wins.
    """
    configured = tmp_path / "my-pg-dump.exe"
    configured.write_text("fake", encoding="utf-8")
    restore = tmp_path / "my-pg-restore.exe"
    restore.write_text("fake", encoding="utf-8")

    tools = resolve_tools(
        pg_dump_bin=str(configured),
        pg_restore_bin=str(restore),
        age_bin=fake_age,
        pg_client_version="16",
    )

    assert tools.pg_dump == str(configured)
    assert tools.pg_restore == str(restore)


def test_the_configured_path_still_wins_even_when_it_is_not_a_version(tmp_path, fake_age):
    """An explicit path is used verbatim, with no version check."""
    configured = tmp_path / "anything"
    configured.write_text("fake", encoding="utf-8")

    tools = resolve_tools(
        pg_dump_bin=str(configured),
        pg_restore_bin=str(configured),
        age_bin=fake_age,
        pg_client_version="16",
    )

    assert tools.pg_dump == str(configured)
    assert tools.pg_restore == str(configured)


# ---- the pin applies to both tools --------------------------------------------------------------------


def test_the_version_pin_is_applied_to_both_tools(fake_installs, monkeypatch, fake_age):
    """`resolve_tools(pg_client_version="16")` gives both tools from 16."""
    _make_installs(fake_installs, ["16", "18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    tools = resolve_tools(age_bin=fake_age, pg_client_version="16")

    assert Path(tools.pg_dump).parent.parent.name == "16"
    assert Path(tools.pg_restore).parent.parent.name == "16"


def test_the_pin_makes_a_missing_version_a_refusal(fake_installs, monkeypatch, fake_age):
    """With a pin that is not installed, the run is refused, not silently changed."""
    _make_installs(fake_installs, ["18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    with pytest.raises(ExecutableMissing) as info:
        resolve_tools(age_bin=fake_age, pg_client_version="16")

    assert "pg_dump" in str(info.value)


def test_without_a_pin_the_tools_are_still_resolved(fake_installs, monkeypatch, fake_age):
    """No pin means no refusal: the default path is unchanged."""
    _make_installs(fake_installs, ["18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    tools = resolve_tools(age_bin=fake_age)

    assert Path(tools.pg_dump).parent.parent.name == "18"
    assert Path(tools.pg_restore).parent.parent.name == "18"


def test_a_pin_is_not_bypassed_by_a_client_found_on_the_path(
    fake_installs, monkeypatch, fake_age
):
    """A pin that is not installed is a refusal, even when PATH has a client.

    This is a real defect that the Windows CI run caught. The discovery
    found no client in the pinned version, and the resolution then fell
    back to `shutil.which("pg_dump")`. On a machine where some *other*
    PostgreSQL client was on the PATH - which is exactly what the CI
    runner had - the backup silently ran with the wrong client and the
    pin did nothing at all.

    The pin exists so that a backup and its restore use the same client.
    A client of a different version is worse than no client at all, so
    the run must be refused.
    """
    _make_installs(fake_installs, ["18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)
    # A different version of the client is reachable on the PATH.
    monkeypatch.setattr(
        tools_module.shutil, "which", lambda name: f"/somewhere/else/{name}.exe"
    )

    with pytest.raises(ExecutableMissing) as info:
        resolve_tools(age_bin=fake_age, pg_client_version="16")

    assert "pg_dump" in str(info.value)


# ---- the Chocolatey client layout --------------------------------------------------------------------


def test_a_chocolatey_client_is_found_by_its_package_version(
    tmp_path, monkeypatch
):
    """The Chocolatey `psql<major>` layout is discovered and pinned correctly.

    The Chocolatey package flattens the client executables out of the
    archive's `pgsql\\bin` directory into its `tools` directory, so there
    is no version directory next to the binaries. The package directory
    name is the only thing that identifies the major version.

    This is the layout the Windows CI job actually produces, because it
    installs the pinned client with Chocolatey.
    """
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "no-program-files"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "no-x86"))
    monkeypatch.setenv("ProgramData", str(tmp_path))
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    tools_dir = _make_chocolatey_install(tmp_path, "16")

    resolved = find_postgres_tool("pg_dump", version="16")

    assert resolved is not None
    assert Path(resolved).parent == tools_dir
    assert Path(resolved).name == "pg_dump.exe"


def test_a_chocolatey_client_of_another_version_does_not_satisfy_the_pin(
    tmp_path, monkeypatch
):
    """A Chocolatey client of the wrong major version does not satisfy a pin."""
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "no-program-files"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "no-x86"))
    monkeypatch.setenv("ProgramData", str(tmp_path))
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    _make_chocolatey_install(tmp_path, "16")

    assert find_postgres_tool("pg_dump", version="18") is None


def test_the_installer_layout_and_the_chocolatey_layout_both_work(
    tmp_path, monkeypatch
):
    """Both Windows client layouts are searched at the same time.

    The pinned client may live in either place, and which one is present
    depends on how the machine was set up. A discovery that understood
    only one of them would refuse a client that is present and correct.
    """
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "no-x86"))
    monkeypatch.setenv("ProgramData", str(tmp_path))
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)

    _make_installs(tmp_path, ["18"])
    _make_chocolatey_install(tmp_path, "16")

    assert find_postgres_tool("pg_dump", version="16") is not None
    assert find_postgres_tool("pg_dump", version="18") is not None

    # With no pin, the newest of the two wins.
    newest = find_postgres_tool("pg_dump")
    assert newest is not None
    assert tools_module._client_version_label(Path(newest)) == "18"


def test_without_a_pin_a_client_on_the_path_is_still_used(
    fake_installs, monkeypatch, fake_age
):
    """The PATH fallback still works when no version was demanded.

    The installed version directory is preferred when there is one, so the
    PATH lookup is only reached when nothing was found in the usual
    install locations. The point of this test is that the PATH fallback is
    NOT disabled when no pin was demanded - the pin must not make the
    lookup stricter than it was.
    """
    _make_installs(fake_installs, ["18"])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)
    monkeypatch.setattr(
        tools_module.shutil, "which", lambda name: f"/somewhere/else/{name}.exe"
    )

    tools = resolve_tools(age_bin=fake_age)

    # The installed 18 directory is preferred over the PATH entry.
    assert Path(tools.pg_dump).parent.parent.name == "18"
    assert Path(tools.pg_restore).parent.parent.name == "18"


def test_without_a_pin_the_path_fallback_is_used_when_nothing_is_installed(
    fake_installs, monkeypatch, fake_age
):
    """With nothing installed, the PATH is still consulted when no pin is set."""
    _make_installs(fake_installs, [])
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: True)
    monkeypatch.setattr(
        tools_module.shutil, "which", lambda name: f"/somewhere/else/{name}.exe"
    )

    tools = resolve_tools(age_bin=fake_age)

    assert tools.pg_dump == "/somewhere/else/pg_dump.exe"
    assert tools.pg_restore == "/somewhere/else/pg_restore.exe"


# ---- POSIX -------------------------------------------------------------------------------------------


def test_on_posix_a_pin_is_honoured_only_by_a_matching_client(monkeypatch):
    """On POSIX the pin is checked against the version the client reports."""
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: False)

    monkeypatch.setattr(tools_module.shutil, "which", lambda name: "/usr/bin/pg_dump")
    monkeypatch.setattr(
        tools_module,
        "_posix_client_matches_version",
        lambda executable, wanted: wanted[0] == 16,
    )

    assert find_postgres_tool("pg_dump", version="16", windows=False) == "/usr/bin/pg_dump"
    assert find_postgres_tool("pg_dump", version="18", windows=False) is None


def test_on_posix_an_unverifiable_client_does_not_satisfy_the_pin(monkeypatch):
    """A client that cannot be asked its version does not satisfy a pin."""
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: False)

    monkeypatch.setattr(tools_module.shutil, "which", lambda name: "/usr/bin/pg_dump")
    monkeypatch.setattr(
        tools_module,
        "_posix_client_matches_version",
        lambda executable, wanted: False,
    )

    assert find_postgres_tool("pg_dump", version="16", windows=False) is None


def test_on_posix_without_a_pin_the_path_is_used(monkeypatch):
    """Without a pin, POSIX behaviour is unchanged."""
    monkeypatch.setattr(tools_module, "_running_on_windows", lambda: False)

    monkeypatch.setattr(tools_module.shutil, "which", lambda name: "/usr/bin/pg_dump")

    assert find_postgres_tool("pg_dump", windows=False) == "/usr/bin/pg_dump"
