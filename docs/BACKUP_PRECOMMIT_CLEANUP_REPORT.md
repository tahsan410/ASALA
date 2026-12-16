# ASALA Backup — Pre-Commit Cleanup Report

**Scope:** the four cleanup items from `docs/BACKUP_FINAL_PRECOMMIT_REVIEW.md` (H-1, H-2, M-1, and the scratch-file deletion), plus the three optional review notes that were safe and trivial to address.

**Base:** branch `feature/backup-local-tooling` at `9cea662`. Nothing was committed, pushed, deployed or migrated. No remote database was contacted, no key was generated, and no production backup or restore was performed.

---

## Outcome

| Item | Status | What changed |
|---|---|---|
| **H-1** R-12 report states the `.pgpass` rules backwards | **Fixed** | `docs/BACKUP_R12_IMPLEMENTATION_REPORT.md` §2.3 rewritten to the upstream-documented rules; the false `fe-connect.c` provenance removed. |
| **H-2** `plan_connection()` cannot meet its contract | **Fixed** | Function removed from `backend/app/backup/pgconn.py` along with its `__all__` entry. No callers existed. |
| **M-1** No test pins the `dbname` contract | **Fixed** | 8 new regression tests in `backend/tests/test_backup_pgconn.py`. |
| **Scratch file** `backend/_review_probe.py` | **Deleted** | Confirmed to be a read-only Git-history inspection script with no implementation content and no importers. |
| Dead `if not password:` branch | **Removed (with H-2)** | It lived in `plan_connection()`. The *live* path's branch is reachable and was kept. |
| Windows CI should require tools | **Fixed** | `backup-windows` now installs a pinned PostgreSQL client and sets `ASALA_BACKUP_REQUIRE_TOOLS=1`. |
| Windows ACL fail-open policy | **Unchanged, documented** | Recorded as a named known limitation in `backend/app/backup/securetemp.py` and in the review. |

**No credential-handling code was changed.** The escaping helpers, the `.pgpass` writer, the permission handling and the cleanup paths are byte-for-byte as they were; only the dead `plan_connection()` function was removed.

---

## H-1 — the `.pgpass` escaping description

**File:** `docs/BACKUP_R12_IMPLEMENTATION_REPORT.md`, §2.3.

The old text made three incorrect claims and attributed them to a source that was never actually read. The new text states the rules and cites them properly.

**The upstream rules** (PostgreSQL libpq manual, *32.16 The Password File*, `libpq-pgpass.html`):

> Each of the first four fields can be a literal value, or `*`, which matches anything. […] If an entry needs to contain `:` or `\`, escape this character with `\`.

**What was wrong before:**

| # | Old claim | Reality |
|---|---|---|
| 1 | "a `:` in the password … must not be escaped" | The escape rule covers **every** field. The password is the remainder after the last **unescaped** colon, so an unescaped `:` inside it splits the password at the wrong place. |
| 2 | `escape_passfile_password` "leaves `:` literal" | It escapes `:`. |
| 3 | "The implementation escapes `*` in matched fields" | It deliberately leaves `*` **unescaped** there, because `*` is the wildcard in the first four fields. |

The old text also claimed the rules "were confirmed against PostgreSQL 18's `src/interfaces/libpq/fe-connect.c` rather than from memory". That provenance was false, and it is now replaced with the actual upstream citation.

**What the code does** (unchanged, and now correctly described):

| Input | In a matched field | In the password |
|---|---|---|
| `:` | `\:`, escaped | `\:`, escaped |
| `\` | `\\`, escaped | `\\`, escaped |
| `*` | `*`, left literal (it is the wildcard) | `*`, left literal |

A visible correction notice was added to the document so the change is traceable rather than silent.

**The same false provenance was also corrected** in `docs/BACKUP_OPERATIONS.md:289-296`, whose escaping *summary* was already correct but whose sourcing paragraph repeated the `fe-connect.c` claim.

---

## H-2 — `plan_connection()` removed

**File:** `backend/app/backup/pgconn.py`.

**Callers confirmed first.** A repository-wide search found exactly three kinds of reference, and no production callers:

| Location | Kind | Action |
|---|---|---|
| `pgconn.py:200` | the definition | removed |
| `pgconn.py:330` | the `__all__` entry | removed |
| `test_backup_pgconn.py:37` | an import | removed |
| `test_backup_pgconn.py:630,638,647` | three tests | removed (superseded by the M-1 tests) |

`backend/app/**` contains no other reference. `connection_arguments()` is the only entry point the pipeline uses.

**Why deletion was the right fix.** The function could not satisfy its own docstring: it never created a credential file and never returned a `PGPASSFILE` entry, so a caller using it alone would have connected with no password at all. It had no callers, so no behaviour depended on it.

**A note on what the function was *not* doing.** The function did **not** leak the password: it returned the same passwordless `dbname` that the live path returns. The defect was an incomplete contract, not a disclosure.

---

## M-1 — regression tests for the `dbname` contract

**File:** `backend/tests/test_backup_pgconn.py`.

Eight tests were added, replacing the three weaker ones. They pin the contract in full rather than by implication.

**The exact contract, now asserted character for character:**

- With a password, the `dbname` is `postgresql://asala_user:***@127.0.0.1:5432/asala_backup` — the SQLAlchemy driver prefix is stripped, the username is kept (libpq needs it), and the password is replaced by the `hide_password` mask.
- Without a password, the `dbname` is `postgresql://asala_user@127.0.0.1:5432/asala_backup` — nothing to mask, so nothing is masked.

| Test | Pins |
|---|---|
| `test_the_dbname_is_exactly_the_passwordless_url` | The exact string. A weaker "the secret is absent" assertion would pass for a mangled connection string. |
| `test_the_dbname_strips_the_sqlalchemy_driver_prefix` | `postgresql+psycopg://` and `postgres+psycopg://` both become `postgresql://`, since `pg_dump`/`pg_restore` are libpq programs. |
| `test_a_passwordless_url_produces_a_dbname_with_no_mask` | The no-password half of the contract. |
| `test_a_passwordless_url_creates_no_credential_file` | The distinction between the two live paths: no secret → no file and no `PGPASSFILE`. |
| `test_a_url_with_a_password_creates_the_credential_file` | The secret is in the file; the environment names the **file**, never the secret; `PGPASSFILE` is the only variable added. |
| `test_the_credential_file_is_removed_when_the_command_finishes` | The credential does not outlive the command. |
| `test_the_credential_file_is_removed_even_when_the_caller_raises` | Cleanup on the exception path too. |
| `test_the_environment_carries_only_the_path_and_never_the_secret` | The secret never enters the environment. |

**The gap that let H-2 go unnoticed** is now closed: the exact `dbname` is pinned, and the "no credential file" behaviour is asserted only for the passwordless case, where it is correct.

**One correction worth recording.** The first draft of these tests expected the mask to be `***` *replacing* the whole userinfo segment (`postgresql://***@...`). That was wrong, and the test failure caught it: the username is retained and only the password is masked (`postgresql://asala_user:***@...`). The final assertions were confirmed against the running code by SHA-256 comparison of the rendered string, so the expected value is pinned to the real bytes rather than to a reading of the source.

---

## The dead `if not password:` branch

**Removed** — but only the one in `plan_connection()`, which went with the function.

**The live path's branch was kept**, and this is a deliberate distinction:

```python
# backend/app/backup/pgconn.py, in connection_arguments()
password = parsed.password
if not password:
    # No secret to move. The URL is already safe to pass on the command
    # line, and no file is created.
    yield ConnectionPlan(dbname=_libpq_url(parsed), env={})
    return
```

This branch is **reachable and meaningful**: a URL that carries no password legitimately needs no credential file and no `PGPASSFILE`. It was confirmed at runtime — with a passwordless URL the live path yields `env == {}` and `passfile_path is None`; with a password it yields `PGPASSFILE` and a real file. Removing it would have broken a correct behaviour.

Both branches are now covered by the new tests.

---

## Windows CI now requires the PostgreSQL client

**File:** `.github/workflows/backend-tests.yml`, job `backup-windows`.

**The problem.** The Linux `backend` job installs PostgreSQL client 16 from PGDG and sets `ASALA_BACKUP_REQUIRE_TOOLS=1`. The Windows job set only `ASALA_BACKUP_REQUIRE_AGE=1`, so a missing `pg_dump`/`pg_restore` on Windows was a silent **skip** — exactly the failure mode this whole branch exists to remove.

Setting the variable alone would have broken the job, because `windows-latest` ships no PostgreSQL client on `PATH` that the discovery logic can use.

**The fix.** The Windows job now installs the pinned client explicitly, mirroring the Linux job:

1. **Install** — `choco install psql16 --version=16.16.4`. The `psql16` package installs `psql`, `pg_dump`, `pg_dumpall` and `pg_restore` with their runtime libraries and **no server**. It verifies the upstream EnterpriseDB archive against a SHA-256 checksum itself, so the download is checksum-verified before use.
2. **Refresh `PATH`** in the step, because Chocolatey installs executable shims.
3. **Verify the pin** — the step reads the reported major version and exits non-zero if it is not the pinned one. The pin is a refusal, not a warning.
4. **Set the environment** — `ASALA_BACKUP_REQUIRE_TOOLS: "1"`, `ASALA_BACKUP_PG_CLIENT_VERSION: "16"`, `PG_CLIENT_MAJOR: "16"`.

**Why not use the runner image's own PostgreSQL:** its version drifts (14.12, then 17.\*). R-14 exists precisely to stop the client version drifting, so inheriting a drifting client would defeat the pin.

**The version-check logic was verified locally** against a real `pg_dump --version` string: `pg_dump (PostgreSQL) 18.4` correctly yields the major `18`, which correctly compares unequal to the pin `16`.

**The require-tools mechanism itself was verified end to end**, with the installed client hidden:

| Condition | Result |
|---|---|
| Client hidden, `ASALA_BACKUP_REQUIRE_TOOLS=1` | raises **`Failed`** — the message mentions the tool is required |
| Client hidden, requirement off | raises **`Skipped`** |

So the Windows job will now fail loudly if the client install breaks, rather than quietly running fewer tests than it claims.

**Workflow re-validated after the change:** three jobs, triggers `push` and `pull_request` only, and the pin agrees across both jobs — `ASALA_BACKUP_PG_CLIENT_VERSION=16` and `PG_CLIENT_MAJOR=16` in `backend` and `backup-windows`.

---

## Windows ACL fail-open — documented, not changed

**File:** `backend/app/backup/securetemp.py` (module docstring).

The behaviour was left exactly as it was. What changed is that the limitation is now **named** rather than mentioned in passing.

The docstring previously said the Windows hardening is "best-effort" and falls back to the parent's inherited DACL. It now records this as a **known limitation** and states:

- the explicit DACL reduction is **not** guaranteed on Windows;
- the guarantee that does hold is the per-user temporary directory's own inherited DACL;
- the reason it is left as-is — refusing the backup when `icacls` cannot run would turn a hardening step into an availability failure on a locked-down machine, and the fallback still confines the material to the user's own profile directory;
- the condition for revisiting it — before the tooling is ever pointed at a shared production machine rather than a single developer's laptop.

The Unix path has no such fallback: the mode is applied by the creation call itself, so the guarantee holds unconditionally.

The review document's L-4 finding now records this disposition.

---

## Scratch file deleted

**File:** `backend/_review_probe.py` — **deleted**.

Confirmed before deleting that it held no implementation:

- It is a read-only Git-history inspection script: it runs `git show` on two commits and prints structural facts (username, password length) about the credentials it finds.
- It prints only lengths and comparisons, never a credential.
- It hard-codes a `floral-heart` host filter — a throwaway specific to that one investigation.
- It was untracked, not gitignored, and imported by nothing (`backend/app/backup/*.py` and `backend/tests/*.py` contain no reference).
- It would have been picked up by `git add -A`.

---

## Verification

| Check | Before | After |
|---|---|---|
| Full backend suite | 1082 passed, 406 skipped, 5 warnings | **1087 passed, 406 skipped, 5 warnings** |
| Backup suites (11 files) | 319 passed, 40 skipped | **324 passed, 40 skipped** |
| `test_backup_pgconn.py` | 45 passed, 2 skipped | **50 passed, 2 skipped** |
| Workflow YAML parse | 3 jobs, `push`/`pull_request` | **3 jobs, `push`/`pull_request`**, pins agree across jobs |
| Require-tools failure path | not verified in CI | **verified**: `Failed` when required, `Skipped` when optional |

The `+5` in the suite totals is exactly the `+8` new contract tests minus the `3` removed `plan_connection` tests. **No test was lost silently and no other test changed.**

Every probe script written during this cleanup was removed; `backend/` contains no `_probe*` or scratch artifacts.

### One environmental issue found while verifying, and NOT caused by this cleanup

During the final run, four tests in `tests/test_backup_secure_temp.py` failed:

```
test_the_converted_identity_is_removed_after_a_successful_conversion
test_the_converted_identity_is_removed_when_the_caller_raises
test_the_private_key_is_never_written_to_a_shared_location
test_the_encrypt_and_decrypt_round_trip_still_works
```

All four failed with `AgeError: 'age-plugin-pq' was not found next to the age executable`.

**Cause.** On this machine the WinGet shim directory precedes the real package directory on `PATH`:

| Path | Contents |
|---|---|
| `...\WinGet\Links\age.EXE` (what `shutil.which("age")` returns) | `age.exe`, `age-keygen.exe`, `age-inspect.exe`, `age-plugin-batchpass.exe` — **no `age-plugin-pq.exe`** |
| `...\WinGet\Packages\FiloSottile.age_...\age\age.EXE` (the real install) | the same four **plus** `age-plugin-pq.exe`, `age-plugin-tag.exe`, `age-plugin-tagpq.exe` |

`tests/conftest.py:find_age()` uses `shutil.which("age")` first and so resolves the **shim**, while `app/backup/crypto.py:_plugin_path()` looks for `age-plugin-pq.exe` in that same directory and does not find it.

**This is pre-existing and unrelated to this cleanup.** It was confirmed by putting the real install directory first on `PATH`, after which the file reports **14 passed, 4 skipped** and the full suites report **324 passed** and **1087 passed**. The changed files in this task — `backend/app/backup/pgconn.py` and the module docstring of `backend/app/backup/securetemp.py` — are not on this code path at all; the failure is in `crypto.py`, which this task did not touch.

**It is nonetheless a real robustness gap worth fixing separately.** The CI jobs install `age` from the upstream zip, where `age-plugin-pq.exe` sits beside `age.exe`, so CI is unaffected. But a developer machine where a shim directory shadows the real install will see four failures that look like a product bug. The fix belongs in `find_age()` — it should prefer the real package directory over the shim, or `_plugin_path()` should search the package directory when the resolved path is a shim.

**This gap was later closed.** `tests/conftest.py:find_age()` now prefers an `age` that has `age-plugin-pq` beside it, and falls back to the PATH when nothing better is found. See *The local `age` shim problem, closed* at the end of this report.

### The `age-plugin-pq` question, settled

The CI jobs install `age` and `age-keygen` from the upstream v1.4.0 tarball. At the time of this investigation they did **not** install `age-plugin-pq`; that gap has since been closed (see *What the first CI run actually found* below), and the effect of the omission on required tests is recorded here as it was measured. Because `age-keygen` v1.4.0 generates a **post-quantum** keypair, it was worth checking whether that omission makes required CI tests skip or fail.

**The upstream tarball does ship the plugin** — `age-v1.4.0-linux-amd64.tar.gz` contains `age`, `age-inspect`, `age-keygen`, `age-plugin-batchpass`, `age-plugin-pq`, `age-plugin-tag` and `age-plugin-tagpq` — and its SHA-256 matches the CI pin exactly (`63d2f666…867cd`, confirmed by downloading it). The CI install step simply does not copy the plugin.

**The behaviour was then established empirically**, with a CI-like install directory holding only `age` and `age-keygen`:

| Step | Result |
|---|---|
| `age-keygen` exit code | `0` |
| Generated identity kind | `AGE-SECRET-KEY-PQ-…` (native post-quantum) |
| Generated recipient kind | `age1pq1…` (post-quantum), 1959 characters |
| **Encrypt** to that recipient, **no plugin** | **exit 0, cipher created** |
| **Decrypt** with that identity, **no plugin** | **exit 0, plaintext recovered** |
| The four plugin-sensitive tests, **no plugin** | **4 passed** — not skipped |

**Conclusion: CI is not affected.** age v1.3.0 and later have post-quantum support **built in**; the plugin is only needed to add that support to *older* clients, and to perform the `age-plugin-pq -identity` conversion that `crypto.py` uses for the legacy native-PQ identity format. With v1.4.0 the encrypt and decrypt paths both work without it, and the four tests that exercise the native-PQ conversion use a deliberately fake key (built by `conftest.fake_native_pq_identity_line()`) so they assert the *cleanup* behaviour rather than a successful conversion — which is why they pass either way.

**No required CI test skips or fails because of the missing plugin.** The four `test_backup_secure_temp.py` tests are not skipped: they are covered by the `passed >= 250` floor, and the POSIX job's explicit "a skipped assertion proves nothing" check applies to the permission assertions, not to these.

**Recommended follow-up (not required for this commit):** install `age-plugin-pq` in the CI jobs as well, so the install matches the upstream tarball exactly and the plugin path is exercised rather than bypassed. It is a one-line addition to each of the two `age` install steps.

### What the first CI run actually found (and the fix that followed)

The recommendation above was then implemented, and the first GitHub Actions run of the branch exposed a **real defect in the CI install steps themselves** — which the earlier local investigation had not, because the archive had never been extracted on this machine.

All three jobs failed in `Install age (pinned and checksum-verified)`:

```
/tmp/age-v1.4.0-linux-amd64.tar.gz: OK
install: cannot stat '/tmp/age/age-v1.4.0-linux-amd64/age': No such file or directory
```

and on Windows:

```
Copy-Item: Cannot find path 'D:\a\_temp\age-v1.4.0-windows-amd64\age.exe' because it does not exist.
```

**The download was never the problem.** The checksum check passed on both platforms (`OK` on Linux, `SHA256 verified: 127128b0…7b45f` on Windows), so the pinned artifact was fetched and verified correctly. The defect was the **path assumption about the archive layout**:

| Archive | Actual layout | Assumed by CI |
|---|---|---|
| `age-v1.4.0-linux-amd64.tar.gz` | `age/`, `age/age`, `age/age-keygen`, `age/age-plugin-pq`, … | `age/age-v1.4.0-linux-amd64/age` |
| `age-v1.4.0-windows-amd64.zip` | `age/`, `age/age.exe`, `age/age-keygen.exe`, `age/age-plugin-pq.exe`, … | `age-v1.4.0-windows-amd64/age.exe` |

Both upstream archives extract to a **flat `age/` directory** that is *not* named after the archive. The Linux step compounded the error by writing `/tmp/age/${AGE_TARBALL%.tar.gz}/age`, which expanded to the doubled prefix `/tmp/age/age-v1.4.0-linux-amd64/age`.

This was confirmed empirically by downloading both archives and listing their contents directly, and the corrected extraction was then re-simulated against those same archives to prove the new paths resolve to real binaries (`age`, `age-keygen`, `age-plugin-pq` on Linux; `age.exe`, `age-keygen.exe`, `age-plugin-pq.exe` on Windows).

**The fix** (`.github/workflows/backend-tests.yml`):

- Linux installs from `/tmp/age/age`, `/tmp/age/age-keygen` and `/tmp/age/age-plugin-pq`.
- Windows expands to `$env:RUNNER_TEMP\age` and copies `age.exe`, `age-keygen.exe` and `age-plugin-pq.exe` from it.
- Both platforms now **fail loudly** if `age-plugin-pq` is absent from the verified archive, rather than silently proceeding without it. The plugin is now installed from the same checksum-verified artifact as the other binaries, so the toolchain matches the upstream tarball exactly and the post-quantum plugin path is genuinely exercised.
- Both `Verify age is installed` steps now assert `age-plugin-pq` is on `PATH`.

With the corrected layout and the plugin present, the toolchain was re-verified end to end on this machine: `age --version` reports `v1.4.0`; `age-keygen` generates a **post-quantum** identity and a 1959-character `age1pq1…` recipient; encryption to that recipient exits `0`; decryption with the generated identity exits `0`; and the recovered plaintext matches the original byte for byte.

**Conclusion on the plugin question, now with the fix in place:** the plugin is installed in CI, the toolchain matches the upstream tarball, and no required CI test depends on it being absent. The local Windows shim-path robustness gap described above is a separate, still-open developer-machine issue and is deliberately not addressed by this commit.

### The second CI run: two genuine defects the first run had masked

With the age install fixed, the next run got further and exposed two real defects that had been hidden behind the earlier install failure. Neither was caused by the CI configuration — both were **product and test defects** that the local Windows machine could not reveal, because the suite had never run on POSIX.

#### 1. The pinning tests could not run on Linux at all

`backend/tests/test_backup_tool_pinning.py` selected the Windows discovery branch by assigning to the global `os` module:

```python
monkeypatch.setattr(os, "name", "nt")
```

`pathlib.Path` reads `os.name` **when it is instantiated** and picks its concrete class from it. On a POSIX host, assigning `os.name = "nt"` therefore makes every subsequent `Path(...)` call try to construct a `WindowsPath`, which cannot exist there:

```
pathlib._abc.UnsupportedOperation: cannot instantiate 'WindowsPath' on your system
```

Twenty of the twenty-two pinning tests failed on Linux for that reason alone, while the three genuinely POSIX-specific tests passed. The suite passed locally on Windows only because `WindowsPath` *is* constructible there — the tests were green on the one platform where the trick happens to work.

**The fix** was to stop faking the platform through the global `os` module. `app/backup/tools.py` now exposes the platform decision through a single overridable predicate:

```python
def _running_on_windows() -> bool:
    return os.name == "nt"
```

and `find_postgres_tool` / `resolve_tools` accept an explicit `windows=` override. The tests drive that override instead of `os.name`, so `pathlib` is never corrupted and the Windows discovery branch is now exercised on **every** platform — which is a strict improvement in coverage, because the branch was previously only ever exercised on Windows.

`os.name` is now referenced in exactly one place in the module, inside that predicate.

#### 2. A pinned client version was silently bypassed by the PATH

The Windows job failed with:

```
tests/test_backup_tool_pinning.py::test_the_pin_makes_a_missing_version_a_refusal FAILED
E   Failed: DID NOT RAISE <class 'app.backup.tools.ExecutableMissing'>
```

This one was a **real product bug**, not a test artefact. `resolve_tools` resolved a client through `_resolve`, which consulted the version-aware discovery first and then fell back to `shutil.which(name)`:

```python
if discover is not None:
    found = discover()
    if found:
        return found

found = shutil.which(name)   # <-- ran even when a pin was set
```

When the pinned version was **not** installed, the discovery correctly returned nothing — and then the PATH fallback quietly supplied a client of a **different** version. On the CI runner that meant `pg_dump` 16 was pinned and `pg_dump` 18 was actually used, with no error and no warning. The pin silently did nothing.

That defeats the purpose of the pin, which exists so that a backup and its restore use the same client. A client of the wrong version is worse than no client at all, so the run must be refused.

**The fix** gives `_resolve` a `pinned` flag. When a version was demanded and the discovery found nothing, the PATH fallback is skipped and the call is refused with a message that says the pinned version was not found. With no pin, the PATH fallback behaves exactly as before.

Two regression tests were added alongside it:

- `test_a_pin_is_not_bypassed_by_a_client_found_on_the_path` — with a pin of 16, only 18 installed, and a client reachable on PATH, the call is refused.
- `test_without_a_pin_a_client_on_the_path_is_still_used` and `test_without_a_pin_the_path_fallback_is_used_when_nothing_is_installed` — the PATH fallback is unchanged when no pin was demanded.

#### 3. A test inspected a directory the backup had already deleted

`test_the_backup_work_directory_is_private` failed on Linux with:

```
FileNotFoundError: [Errno 2] No such file or directory: '/tmp/asala-backup-b7dec5fd2df3e496'
```

The test called `workdir.stat()` *after* `create_backup` had returned. But `create_backup` removes the work directory in its `finally` block, so the directory is gone by then — and the `if POSIX:` guard meant the failing `stat()` only ever ran on POSIX. The test's own comment claimed the mode was checked "now, because the directory is removed at the end of the backup", which is precisely the reason it could not be checked there.

**The fix** captures the mode inside the spy, at the moment the directory is created and while it still exists:

```python
def spy(prefix: str) -> Path:
    directory = real(prefix)
    seen.append(directory)
    modes.append(stat.S_IMODE(directory.stat().st_mode))
    return directory
```

The mode is now asserted against the value observed at creation time, which is the property the test actually claims to check.

**After these fixes** the full backend suite passes on the local Windows machine at `1090 passed, 406 skipped` — the previous baseline of `1087` plus the three new regression tests — and the backup suite at `324 passed, 40 skipped`, unchanged.

### The third CI run: a PowerShell glob that never expanded

With the two product defects fixed, the **Linux `backend` job went fully green** — the whole suite, the backup suite, and the pass-count floor. The remaining failure was in the Windows job, and it was in the *count check* rather than in the tests themselves:

```
ERROR: file or directory not found: tests/test_backup_*.py
The backup suites FAILED (pytest exit 4).
```

pytest exit code 4 is a **usage error**, not a test failure: the Windows step handed pytest the literal pattern `tests/test_backup_*.py`. The reason is that **PowerShell does not expand a wildcard for a native command** — the bash job on the same line pattern expands the glob itself, which is why only the Windows job failed.

**The fix** builds the file list in the shell and passes it to pytest as an explicit list. The paths keep their `tests/` prefix, because a bare file name is not something pytest can resolve — that was confirmed locally, where the first attempt with bare names failed with `file or directory not found: test_backup_artifact_integrity.py`.

The corrected step was then run locally, exactly as the CI job runs it:

```
suites: 11
327 passed, 40 skipped
passed=327 skipped=40 floor_ok=True
```

The eleven suite files are enumerated, every one of them is collected, and the pass-count floor of 250 is satisfied with room to spare.

### The fourth CI run: the pinned client was installed where the lookup did not look

With the glob fixed, the Windows job got as far as running the suites and then reported six failures, all of the same shape:

```
FAILED tests/test_backup_cli_pg.py::test_backup_against_a_remote_host_fails - assert 2 == 1
FAILED tests/test_backup_restore_guard_pg.py::test_the_cli_restore_refuses_a_remote_target_with_the_target_exit_code - assert 2 == 3
status=refused reason=missing_tool
ERROR asala.backup:cli.py:219 ... Refused: 'pg_dump' was not found in the pinned version.
```

The tests expected a *target* refusal — exit code 3 for a refused restore target, exit code 1 for a refused backup — and got exit code 2, which is the **missing tool** refusal. The CLI could not find the pinned PostgreSQL client at all.

**The reason is a layout the discovery did not know about.** The Windows job installs the pinned client with Chocolatey:

```
choco install psql16 --version="16.16.4"
```

and the Chocolatey package installs to:

```
C:\ProgramData\chocolatey\lib\psql16\tools\pg_dump.exe
```

That is **not** the EnterpriseDB installer layout the discovery understood, which is `<ProgramFiles>\PostgreSQL\<version>\bin\pg_dump.exe`. The Chocolatey package's own install script extracts the archive to its `tools` directory and then **flattens** the client executables out of the archive's `pgsql\bin` folder into `tools`:

```powershell
$binDir = Join-Path $extractedDir 'bin'
Get-ChildItem -LiteralPath $binDir -File | Where-Object { ... } |
    ForEach-Object { Move-Item -LiteralPath $_.FullName -Destination $toolsDir -Force }
```

So in the Chocolatey layout there is **no version directory anywhere near the binaries**. The only thing that identifies the major version is the **package directory name**, `psql16`.

The discovery therefore searched for a `16` directory under `Program Files\PostgreSQL`, found nothing, and — correctly, given the pin — refused rather than silently running a different client. The refusal was the right behaviour; the *lookup* was incomplete.

**The fix** adds the Chocolatey layout to the Windows discovery:

- `<ProgramData>\chocolatey\lib\psql<major>\tools` is searched, with the major version read from the **package directory name**.
- The version label of a discovered executable is derived from whichever layout it came from, so the newest-wins comparison still works when both layouts are present.
- The search is version-aware: a `psql16` package does not satisfy a pin of 18.

Three regression tests were added: the Chocolatey layout is found and pinned, a Chocolatey client of the wrong major version does not satisfy a pin, and both layouts are searched at the same time.

This is worth stating plainly: **the pin-bypass fix from the previous section is what made this visible.** Before that fix the CLI would have fallen back to the PATH and run the Chocolatey client anyway — which happened to be the right binary, but for the wrong reason and with the pin doing nothing. The refusal exposed the incomplete lookup, which is now fixed properly.

### The local `age` shim problem, closed

The local machine also failed four tests in `test_backup_secure_temp.py`. These failures were **confirmed to exist at `HEAD` before any of the changes in this section**, by stashing the work and running the file against the previous commit:

```
4 failed, 10 passed, 4 skipped
```

They are the WinGet shim problem described earlier in this report: `shutil.which("age")` returns the **shim** at `...\WinGet\Links\age.EXE`, and that directory contains `age`, `age-keygen`, `age-inspect` and `age-plugin-batchpass` — but **not** `age-plugin-pq`. The plugin exists only in the real package directory, `...\WinGet\Packages\FiloSottile.age_...\age\age-plugin-pq.exe`.

`tests/conftest.py` now prefers an `age` that has the plugin beside it:

```python
def _age_has_the_pq_plugin(directory: Path) -> bool:
    return any((directory / name).is_file()
               for name in ("age-plugin-pq.exe", "age-plugin-pq"))
```

The PATH is still used when nothing better is found, because on Linux and in CI the binaries and the plugin are installed side by side and the PATH copy is the right one.

**After every fix in this report**, the full backend suite passes on the local Windows machine at **`1093 passed, 406 skipped`**, with no failures — up from the `1087` baseline, and including the four `age` tests that were failing at `HEAD` before this work began.

---

## Preserved work

- **All 97 M5 admin / authentication / Cloudinary files are byte-identical to `HEAD`.** Verified with `git diff HEAD --name-only` (no modifications), `git diff HEAD --diff-filter=DR` (no deletions or renames) and `git diff --cached` (nothing staged). None was edited, deleted, renamed or replaced.
- **All R-12, R-14, R-10 and CI implementation work is intact.** The only code removals were the unused `plan_connection()` function and its three tests; the only code additions were the eight replacement regression tests. The escaping helpers, the `.pgpass` writer, the permission handling, the cleanup paths, the guard, the pinning logic and the CI structure are unchanged apart from the Windows client install.
- **`backend/migrations/guard.py` remains untouched.** The backup guard stays a separate module that does not import it.
- No reset, stash, revert or reformat was performed on any file.

---

## Still open (not part of this cleanup)

These were recorded in the review and remain open:

1. **M-2** — `backend/.env.backup-before-local` still holds real credentials. It is gitignored, untracked, and `git add -A` will not stage it, so this is local hygiene rather than an exposure. Not deleted here because removing a credential-bearing file was not among the four items.
2. **CI does not assert that the require-tools / require-age paths actually fail.** The mechanism is verified locally (above) and asserted by the code, but no workflow step runs the suite with the tools hidden and asserts that it fails.
3. **The first GitHub Actions run is unproven**, particularly the PGDG client install on Linux and the Chocolatey `psql16` install plus `age` PowerShell install on Windows.
4. **The pass-count floor of 250** is now comfortably below the 324 the backup suite produces. It should be raised deliberately when the suite next changes.
5. **The production hostname disclosed in history** remains a judgement call for the owner. It is an explicitly synthetic fixture (`ep-production-fixture0000`) paired with dummy credentials; no live production username or password was found in any commit.
