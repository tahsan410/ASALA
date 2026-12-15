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

**Conclusion: CI is not affected.** age v1.3.0 and later have post-quantum support **built in**; the plugin is only needed to add that support to *older* clients, and to perform the `age-plugin-pq -identity` conversion that `crypto.py` uses for the legacy native-PQ identity format. With v1.4.0 the encrypt and decrypt paths both work without it, and the four tests that exercise the native-PQ conversion use a deliberately fake key (`AGE-SECRET-KEY-PQ-TESTONLYNOTAREALKEY`) so they assert the *cleanup* behaviour rather than a successful conversion — which is why they pass either way.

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
