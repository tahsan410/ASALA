# Backup CI Implementation Report

**Scope:** the CI remediation from `docs/BACKUP_SECURITY_REMEDIATION_PLAN.md`
section 5 — install a pinned `age`, make required age-dependent tests **fail**
rather than skip, and give the POSIX permission assertions a job that
genuinely executes them.
**Status:** Complete and locally verified on Windows (`c:\dev\ASALA`).
**R-12 and R-14/R-10:** preserved unchanged.

---

## 1. The gap that was closed

Three separate problems, all of them the same shape — **a security guarantee
that nothing was actually verifying**.

| # | Problem | Consequence before |
|---|---|---|
| **A** | `age` was never installed in CI. Every age-dependent test skipped silently. | The encryption round-trip, the identity-cleanup guarantees and the whole backup pipeline were **never executed**. A regression that broke `age` handling, or that stopped the plaintext dump from being deleted, would merge green. |
| **B** | The POSIX permission assertions are `@pytest.mark.skipif(not POSIX, ...)`. | The `0o700` directory and `0o600` file guarantees — the whole of R-02, R-03 and R-15 — rested on assertions that had **no recorded execution** on any platform. |
| **C** | The service was `postgres:16` while the client came from the runner image. | Version drift, surfacing as a confusing failure unrelated to the code under test. |

The skip was **not one helper in one file**. It was at least five helpers
across five files, plus a separate PostgreSQL-client skip in a sixth. Every
one of them had to change for the guarantee to hold.

---

## 2. The mechanism

### 2.1 Required tools fail; optional tools skip

The decision is made by the **environment**, not by a marker, so the local
developer experience is unchanged and CI is strict:

| Environment | A missing `age` |
|---|---|
| Nothing set (a developer laptop) | The test **skips**. The tool is genuinely optional there. |
| `ASALA_BACKUP_REQUIRE_AGE=1` (CI) | The test **fails**. The tool is mandatory. |

A pytest marker was rejected for a specific reason: a marker has to be
remembered on every test that needs it, and **a test that forgets it still
skips silently** — which is the exact failure mode being fixed. An
environment variable states a precondition that a test can check directly,
with no per-test bookkeeping and nothing to forget.

The two variables are separate because the two tools are installed by
different steps and a job may reasonably require one but not the other:

| Variable | Covers |
|---|---|
| `ASALA_BACKUP_REQUIRE_AGE=1` | `age` and `age-keygen` |
| `ASALA_BACKUP_REQUIRE_TOOLS=1` | `pg_dump` and `pg_restore` |

### 2.2 One implementation, not six

All the tool lookups now live in **one** file, `backend/tests/conftest.py`. A
file-local helper in one test file cannot enforce anything about the other
five, and the whole point of the change is that the behaviour is the same
everywhere.

`conftest.py` provides:

| Helper | Behaviour |
|---|---|
| `age_or_skip()` | The `age` executable — **fails** when required, skips when optional. Searches `PATH`, then the known WinGet location (per-user install, often not on the PATH of the test process). |
| `age_keygen_or_skip(age)` | The `age-keygen` sibling executable. |
| `age_recipient_or_skip(age, key_file)` | Generates a disposable keypair and returns the public recipient. **Every** failure — a missing keygen, a non-zero exit, an unreadable file, an unparseable output — is a failure when required, not only a missing tool. |
| `postgres_tool_or_skip(name)` | A PostgreSQL client tool — fails when required. |

The `age_recipient_or_skip` helper is the important one: it does not merely
check that `age` exists, it checks that `age` **works**. A keygen that
returns non-zero, or that produces output the code cannot read, is a real
defect — and previously it was reported as a skip.

### 2.3 The failure message

```
Failed: The 'age' tool is required by this test run but was not found.
This test run requires it. Set ASALA_BACKUP_REQUIRE_AGE=1 only where the
tool is installed; a tool that is silently missing is the failure this
check exists to prevent.
```

It names the tool and the reason. It carries no path, no URL and no
credential.

---

## 3. The workflow

`.github/workflows/backend-tests.yml` now has **three jobs**. There are
**no scheduled triggers** — the workflow runs on `push` and `pull_request`
only, as before.

```mermaid
flowchart TD
  Push["push / pull_request"] --> Backend["backend (ubuntu-latest)"]
  Push --> Posix["backup-posix-permissions (ubuntu-latest)"]
  Push --> Win["backup-windows (windows-latest)"]
  Backend --> AgeA["age v1.4.0 + SHA-256 verified"]
  Backend --> PgA["postgresql-client-16 installed explicitly"]
  Backend --> ReqA["REQUIRE_AGE=1 + REQUIRE_TOOLS=1"]
  Backend --> FloorA["pass-count floor 250"]
  Posix --> Perm["0o700 / 0o600 assertions RUN"]
  Posix --> NoSkip["a skip here FAILS the job"]
  Win --> AgeW["age v1.4.0 + SHA-256 verified"]
  Win --> WinPaths["Windows-specific paths"]
  Win --> FloorW["pass-count floor 250"]
```

### 3.1 Job: `backend` (ubuntu-latest) — unchanged shape, stricter meaning

| Step | Purpose |
|---|---|
| *Install age (pinned and checksum-verified)* | Downloads `age-v1.4.0-linux-amd64.tar.gz`, verifies it against the upstream SHA-256 with `sha256sum --check --strict`, and installs `age` and `age-keygen`. |
| *Verify age is installed* | Runs `age --version` and `command -v`. **A silently absent tool is the whole problem, so this must fail the job.** |
| *Install the pinned PostgreSQL client* | Installs `postgresql-client-16` from the PGDG apt repository and puts `/usr/lib/postgresql/16/bin` first on the PATH. |
| *Verify the pinned PostgreSQL client* | Prints the client versions and **asserts** that `pg_dump`'s major version equals the pinned one. |
| *Create the database schema* | `alembic upgrade head`, as before. |
| *Run all tests* | `python -m pytest -v`, as before. |
| *Run the backup suites* | The backup suites on their own, verbosely. |
| *Check the backup suites actually ran* | Asserts the pass count is at or above the floor, and fails on a non-zero pytest exit. |

The PostgreSQL client is installed **explicitly** rather than inherited from
the runner image. This matters: `ASALA_BACKUP_PG_CLIENT_VERSION=16` is a
refusal when the pinned version is not the one installed, so if the runner
image shipped a 17 client every backup test would refuse and the job would
fail. Installing the client removes the dependency on the image — which is
precisely the drift R-14 was written to close.

### 3.2 Job: `backup-posix-permissions` (ubuntu-latest) — the new one

This job exists because the POSIX permission assertions are the **only**
tests that can prove the `0o700`/`0o600` guarantees, and they are skipped
on Windows. It runs on Linux, needs **no database**, and runs in parallel
with the main job — so it is fast and cannot be masked by a database
failure.

| Step | Purpose |
|---|---|
| *Install age* + *Verify age* | Same pinned, checksum-verified install. `age` is not needed by the permission assertions themselves, but the same module also contains the age round-trip, and a silent skip would mean the module was only partly verified. |
| *Run the POSIX permission assertions* | Runs the permission tests with `-rs`, then **fails the job if the summary contains "skipped"**. A skipped permission assertion on Linux proves nothing, so a skip is an error here. |
| *Prove the permission assertions are not vacuous* | Runs each of the four required assertions **individually** and fails if any does not pass. A `-k` filter that matched nothing would pass vacuously; this step cannot. |

The four individually-run assertions are:

| Test | Guarantee |
|---|---|
| `test_the_unix_mode_is_applied_at_creation_not_after` | The mode is applied **at creation**, not afterwards — otherwise there is a window in which the file is world-readable. |
| `test_restrict_unix_defeats_a_permissive_umask` | The mode survives a permissive umask. |
| `test_a_private_directory_is_not_world_readable` | The directory is not world-readable. |
| `test_a_private_file_is_not_world_readable` | The file is not world-readable. |

### 3.3 Job: `backup-windows` (windows-latest) — the new one

**There was no Windows CI at all before this change** — every workflow in
the repository ran on `ubuntu-latest`. Nothing was lost by adding this
job; but much of the backup subsystem is Windows-only in practice:

- the PostgreSQL client is discovered under `C:\Program Files\PostgreSQL\<version>\bin`;
- the credential file's privacy is expressed as an **ACL**, not a POSIX mode;
- `age` is installed per user through WinGet.

None of that was exercised by any automated run. The job runs the
Windows-specific suites — the R-12 `.pgpass` handling, the R-14 client
discovery and pinning, the private-directory ACL behaviour, and the R-10
pooled-host pre-filter — and then the whole backup suite with the same
pass-count floor.

`windows-latest` is a **public** runner, so this adds no paid runner and
no paid service.

The POSIX mode assertions are **expected to skip** in this job, because
POSIX mode bits are not meaningful on Windows. The job therefore does not
assert "no skips" — it asserts that the Windows-specific tests actually
ran.

---

## 4. Verification

### 4.1 The workflow parses and has the intended shape

```
jobs: ['backend', 'backup-posix-permissions', 'backup-windows']
backend:               ubuntu-latest,  12 steps
backup-posix-permissions: ubuntu-latest, 7 steps
backup-windows:        windows-latest, 7 steps
triggers: {'push': None, 'pull_request': None}
```

No `schedule` key — no scheduled workflow is activated.

### 4.2 The required-tool mechanism was proven in both directions

**Age present → the age-dependent tests RUN.** With `age` on the PATH, the
remaining skips were enumerated with `-rs` and **every one** was
`ASALA_TEST_DATABASE_URL is not set` or `POSIX permission bits only` — no
age skip remained.

**Age absent + `ASALA_BACKUP_REQUIRE_AGE=1` → FAILURE, not a skip.**

```
FAILED tests/test_backup_secure_temp.py::test_a_plugin_identity_is_used_unchanged
FAILED tests/test_backup_secure_temp.py::test_a_native_pq_identity_is_converted_into_a_private_location
2 failed, 16 deselected
```

**Age absent + variable unset → SKIP, as before.** The developer experience
is unchanged:

```
SKIPPED [2] tests/conftest.py:161: the age CLI was not found
2 skipped, 16 deselected
```

**Whole-suite proof.** With `ASALA_BACKUP_REQUIRE_AGE=1` **and**
`ASALA_BACKUP_REQUIRE_TOOLS=1` and both tools absent:

```
10 failed, 291 passed, 25 skipped, 33 errors
```

The failures are the required-tool failures; the skips that remain are
database-only and POSIX-only. No age or client-tool test skipped.

### 4.3 The pass-count floor was checked against real output

The extraction logic was run against the actual pytest summary:

```
319 passed, 40 skipped in 37.18s
parsed passed=319 ; floor check (>=250): True
```

The floor is **250**. The backup suites collect **359** tests and pass
**319** on a developer machine with no database at all; in CI, with
PostgreSQL and `age` both present, the count is higher. The floor is set
well below the observed count so that adding a test never breaks the
build, and well above zero so that a suite which has collapsed into skips
fails loudly.

The Windows job's floor is the same value, and it was verified against the
no-database scenario (319 passed), because that job has no database
service.

### 4.4 The `tee` masking problem was fixed

`python -m pytest ... | tee summary.txt` **masks pytest's exit status**: the
step's status is `tee`'s, which is 0 even when pytest fails. Both jobs now
capture `PIPESTATUS[0]` explicitly and fail on a non-zero pytest exit, so a
genuinely failing suite cannot pass a step.

### 4.5 The pinned client was checked against the R-11 rule

```
16.10 dump + 16.10 restore -> compatible (R-11 check passes)
18.4 dump + 16.10 restore  -> refused
```

Pinning **both** tools to 16 means the dump and restore versions match, so
the R-11 compatibility check passes rather than refusing the job.

The pin was also verified against the real local installation:

```
no pin  -> C:\Program Files\PostgreSQL\18\bin\pg_dump.exe
pin 18  -> C:\Program Files\PostgreSQL\18\bin\pg_dump.exe
pin 16  -> None          (refused - not installed)
pin 17  -> None          (refused - not installed)
```

### 4.6 Test results

| Suite | Result |
|---|---|
| Backup suites, `age` present | 319 passed, 40 skipped |
| Backup suites, no `age`, no `ASALA_TEST_DATABASE_URL` | 319 passed, 40 skipped |
| Backup suites, tools required but absent | 10 failed, 291 passed, 25 skipped, 33 errors |
| **Full backend suite** | **1082 passed, 406 skipped, 5 warnings** |

The full-suite count rose from 1081 to 1082: one test that used to skip now
passes, and no test regressed.

### 4.7 Secrets and unintended changes

A secret scan over every changed file found only **pre-existing**
placeholders — the literal `[REDACTED]` in three test files and a
`../../etc/passwd` path-traversal fixture. No credential, key or URL with
an embedded password appears in any changed file.

The workflow contains exactly three URLs, all legitimate upstream sources:

- `https://github.com/FiloSottile/age/releases/download/`
- `https://apt.postgresql.org/pub/repos/apt`
- `https://www.postgresql.org/media/keys/ACCC4CF8.asc`

The `age` checksums are the ones published by the upstream v1.4.0 release:

| Artifact | SHA-256 |
|---|---|
| `age-v1.4.0-linux-amd64.tar.gz` | `63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd` |
| `age-v1.4.0-windows-amd64.zip` | `127128b0b996b289f83515cf623665c720260cbfbb3546fbf5954e5f50b7b45f` |

---

## 5. Changed files

### Added

| File | Purpose |
|---|---|
| `backend/tests/conftest.py` | The shared required-tool mechanism: `age_or_skip`, `age_keygen_or_skip`, `age_recipient_or_skip`, `postgres_tool_or_skip`, and the `ASALA_BACKUP_REQUIRE_AGE` / `ASALA_BACKUP_REQUIRE_TOOLS` readers. |
| `docs/BACKUP_CI_IMPLEMENTATION_REPORT.md` | This report. |

### Modified

| File | Change |
|---|---|
| `.github/workflows/backend-tests.yml` | Three jobs; pinned checksum-verified `age` install; verification steps; the pinned PostgreSQL client install and verification; the required-tool environment; the POSIX permission job; the Windows job; the pass-count floor; the `PIPESTATUS` fix. |
| `backend/tests/test_backup_secure_temp.py` | `_age_executable()` and the three inline keygen blocks now use the shared helpers. |
| `backend/tests/test_backup_cli_pg.py` | The `age_executable` fixture now uses the shared helper. |
| `backend/tests/test_backup_pipeline_pg.py` | `_find_age()`, the `tools` fixture and the `age_keypair` fixture now use the shared helpers. |
| `backend/tests/test_backup_artifact_integrity.py` | The inline age lookup and keygen block now use the shared helpers. |
| `backend/tests/test_backup_pg_version_and_names.py` | The age lookup, the keygen block and the five `pg_restore` lookups now use the shared helpers. |
| `backend/tests/test_backup_restore_guard_pg.py` | `_find_age()`, the `tools` fixture and the `age_keypair` fixture now use the shared helpers. |

**No application source was changed.** The CI work touches only the workflow
and the test files.

---

## 6. Remaining risks and limitations

1. **The workflow has not been executed on GitHub.** It has been validated
   structurally (YAML parsed, job names, runners, triggers, step inventory)
   and every command has been checked against real local output, but a
   workflow only proves itself when it runs. The first push will be the
   real test — particularly the PGDG apt step and the `sha256sum --check`
   step, both of which depend on the runner image's contents.

2. **The Windows job's `age` install uses PowerShell**, not bash. The
   `Get-FileHash` checksum comparison is case-insensitive on the hash and
   the archive layout (`age/` directory inside the zip) matches the
   upstream release, but this path has not been executed on a Windows
   runner.

3. **The PGDG apt repository may move or the key may rotate.** The install
   step fetches `ACCC4CF8.asc` at run time, so it follows the current key.
   If the repository layout changes, the step fails loudly — which is the
   intended behaviour, but it means the job is not hermetic in the same way
   the `age` install is.

4. **`pg_dump --version` is parsed with a `grep -oE '[0-9]+'`**, which takes
   the first number in the string. For `pg_dump (PostgreSQL) 16.10` that
   is `16`, which is correct. It would be wrong only for a tool whose
   output began with a different number, which no PostgreSQL client does.

5. **The pass-count floor is a maintenance obligation.** It must be raised
   deliberately when tests are added and reviewed when the suite shrinks.
   It is set at 250 against an observed 319, so ordinary additions do not
   break the build, but a large deletion would not be caught by it either.

6. **The 40 remaining local skips are not all addressed by CI.** They are
   either `ASALA_TEST_DATABASE_URL is not set` — covered in CI, where the
   database exists — or `POSIX permission bits only` — covered by the
   dedicated Linux job. Both categories are now exercised somewhere.

7. **The `ASALA_BACKUP_REQUIRE_TOOLS` variable is honoured for the
   PostgreSQL client tools in the tests**, but the application itself still
   refuses a missing tool in the same way it always has. Nothing about the
   runtime behaviour changed.

8. **No remote database was contacted.** The local PostgreSQL 18.4 client
   was used for the pin verification only; no Neon or other remote host was
   contacted, no migration was run, no key was generated, and nothing was
   deployed, committed or pushed.

---

## 7. Recommended follow-up

- Watch the first CI run. The PGDG client install and the Windows `age`
  install are the two steps most likely to need adjustment.
- Consider a `schedule` trigger for a weekly backup-suite run — **not**
  activated here, and deliberately so.
- Consider extending the `ASALA_BACKUP_REQUIRE_TOOLS` mechanism to the
  `pg` marker itself, so that a missing database fails rather than skips
  in the CI jobs that provide one.
- Raise the pass-count floor when the suite grows, and record the reason in
  the workflow comment as it already asks.
