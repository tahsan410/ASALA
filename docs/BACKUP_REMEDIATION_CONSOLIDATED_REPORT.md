# Backup Security Remediation — Consolidated Report

**Scope:** the complete approved remediation sequence from
`docs/BACKUP_SECURITY_REMEDIATION_PLAN.md` — R-12, R-14, R-10 and the CI
coverage gap.
**Status:** Complete and locally verified on Windows (`c:\dev\ASALA`).
**Report date:** 2026-12-15.

---

## 1. What was done, in one table

| # | Item | Classification | Outcome |
|---|---|---|---|
| **R-12** | The database password must not appear in the `pg_dump`/`pg_restore` argument vector. | **Security** (S1) | Done. The password now travels through libpq's `.pgpass` mechanism via `PGPASSFILE`, never through `argv`. |
| **R-14** | The PostgreSQL client was selected by "newest installed", with a docstring claiming it matched the server. | Reliability (N1) | Done. An opt-in version pin selects a specific major release line; a pin that is not installed is a **refusal**, never a fallback. |
| **R-10** | The pooled-host check was documented as a security control; it is not one. | Documentation (N2) | Done. The helper was renamed, the docstring rewritten, and the real boundary documented — with **no behaviour change**. |
| **CI** | The age-dependent tests skipped silently; the POSIX permission assertions never ran. | **Security** (S2, S3) | Done. `age` is pinned and checksum-verified, required tools **fail** rather than skip, and a dedicated Linux job genuinely executes the `0o700`/`0o600` assertions. |

**The three genuine security requirements are all met.** S1 (password out of
the argument vector), S2 (age-dependent tests actually run) and S3 (the
POSIX permission assertions execute on Linux).

---

## 2. The findings, stated honestly

Two of the four items were **not** the vulnerabilities the original review
claimed, and the reports say so plainly rather than overstating.

### R-10 was never exploitable

The review said the pooled-host check "is bypassable by naming". The
measurement showed the opposite conclusion. The name check *does* miss
`pgbouncer.internal` and `pool.prod.internal` — but it is **not the
control**. A pooled host that is not on the allow-list is refused by the
allow-list, and a pooled host that *is* on the allow-list was admitted by a
deliberate operator decision.

The finding is therefore: **the name check adds nothing beyond what the
allow-list already provides.** It was a *documentation* gap — the code's own
comments implied a guarantee it does not give.

The real boundary is a **pair** — the allow-lists (operator intent) and
`verify_connected_database` (live proof that the session is bound to the
named database). The name check is a third, redundant layer, and is now
named `_looks_like_a_pooled_host_name` so that nobody later "simplifies" it
into a real control or removes it believing it is load-bearing.

**The one genuine residual limitation** is documented rather than papered
over: for an allow-listed pooled host, `current_database()` is the only
remaining guarantee, and on a transaction-pooling proxy that name is not
guaranteed to identify the database the dump came from. No technical pooler
detection was attempted, because libpq offers no reliable portable way to
ask, and a half-working detection would be a false sense of assurance.

### R-14's consequence is a refusal, not a mishandling

R-11 already refuses an incompatible dump/restore pair *before* `pg_restore`
runs, so the worst outcome of the version drift is a clear refusal at
restore time. That is why R-14 is a reliability item and not a security
one.

---

## 3. Architecture after the remediation

```mermaid
flowchart TD
  subgraph CI["CI (GitHub Actions)"]
    BJ["backend job (ubuntu)"]
    PJ["backup-posix-permissions (ubuntu)"]
    WJ["backup-windows (windows)"]
    Age["age v1.4.0 + SHA-256 verified"]
    Pg["postgresql-client-16 pinned"]
    BJ --> Age
    PJ --> Age
    WJ --> Age
    BJ --> Pg
  end

  subgraph Guard["The guard: the REAL boundary"]
    AL["Allow-lists (operator intent)"]
    ID["verify_connected_database (technical)"]
    PF["_looks_like_a_pooled_host_name (redundant pre-filter)"]
  end

  subgraph Cred["R-12: credential handling"]
    PG["pgconn.py"]
    PP[".pgpass in private work dir, 0600 / restricted ACL"]
    ENV["merged_environment: PGPASSFILE + PATH, SYSTEMROOT, TEMP"]
    PG --> PP
    PG --> ENV
  end

  subgraph Tools["R-14: client selection"]
    Pin["ASALA_BACKUP_PG_CLIENT_VERSION"]
    Refuse["pin not installed = REFUSAL"]
    Pin --> Refuse
  end

  BJ --> Guard
  BJ --> Cred
  BJ --> Tools
  WJ --> Cred
  WJ --> Tools
  PJ --> Cred
```

---

## 4. The four changes in detail

### 4.1 R-12 — the password out of the argument vector

The mechanism is libpq's own `.pgpass` format, selected through the
`PGPASSFILE` environment variable, because it moves the password from
`argv` into the environment and the file is created inside the backup's
already-private work directory.

| Property | How it is satisfied |
|---|---|
| Password absent from `argv` | The subprocess receives a **passwordless** URL; the credential is only in the `.pgpass` file. |
| `PGPASSFILE` supplied | `tools.merged_environment()` copies the inherited environment and layers `PGPASSFILE` on top — `PATH`, `SYSTEMROOT` and `TEMP` are preserved. |
| Correct escaping | Two regimes, confirmed against PostgreSQL 18's `fe-connect.c`: matched fields escape `:` and `\`; the **password escapes only `\`**, because libpq treats it as the remainder after the last unescaped colon. Escaping a `:` in the password would change its value. `*` is escaped in matched fields so it cannot widen into a wildcard. |
| Permissions | Unix mode `0600` — which libpq *requires*, as it ignores a group/world-readable file. Windows relies on the private parent directory plus a restricted ACL. |
| Cleanup on every exit | Deleted in a `finally` block: success, non-zero exit, exception, `KeyboardInterrupt`, and the separate `pg_restore --list` call site. |
| No leakage in logs | No password, no credential-file contents, no credential-bearing URL is ever logged. |

A URL with a password but **no host** is **refused**, because it cannot be
expressed in a `.pgpass` file and the only fallback would be putting the
password back into `argv`.

**Mutation testing** confirmed the tests bite: raw-URL-in-argv → 3 failures,
missing `PGPASSFILE` → 3, missing cleanup → 5, dropped matched-field
escaping → 4, wrong `*` escaping → 1, credential file moved to a shared
location → 31.

### 4.2 R-14 — the version pin

`ASALA_BACKUP_PG_CLIENT_VERSION=16` pins **both** `pg_dump` and
`pg_restore`.

| Rule | Behaviour |
|---|---|
| Unset | Newest installed wins — unchanged, so every existing install keeps working. |
| Set to a major | Only that release line qualifies; `16.2` satisfies a pin of `16`. |
| Pinned version absent | A **refusal** — never a fallback to another version or to `PATH`. |
| A path is also configured | The **path wins** — the pin changes fallback order, not a deliberate choice. |
| Pin unparseable | A refusal, not treated as "no pin". |
| POSIX | Honoured only if the resolved client reports that version; otherwise a refusal, never a silent no-op. |

The comparison is **numeric**, so `18.10` beats `18.4`. `PostgreSQL\dev` is
skipped rather than crashing the scan.

### 4.3 R-10 — the boundary, stated accurately

No behaviour change. The same hosts are refused as before, and the
pre-existing guard tests pass **unchanged**. The changes are the rename, the
docstring, the call-site comment, and the reworded refusal message — which
now says the host *looks like* a pooled host and that this is a check on the
name, so the wording matches the real guarantee.

### 4.4 CI — the coverage gap

Three jobs now exist. `age` is pinned to v1.4.0 and verified against the
upstream SHA-256. `ASALA_BACKUP_REQUIRE_AGE=1` and
`ASALA_BACKUP_REQUIRE_TOOLS=1` turn a missing tool into a **failure**
rather than a skip. The dedicated Linux job runs the four POSIX permission
assertions individually and **fails if any of them skips**. The Windows job
covers the Windows-specific paths, which no job had ever exercised.

---

## 5. Changed files — the complete list

### Added

| File | Item |
|---|---|
| `backend/app/backup/pgconn.py` | R-12 — URL parsing, the passwordless connection string, the private `.pgpass` file, `PGPASSFILE`, cleanup, the hostless-URL refusal. |
| `backend/tests/test_backup_pgconn.py` | R-12 — 44 tests. |
| `backend/tests/test_backup_pipeline_argv.py` | R-12 — 11 tests. |
| `backend/tests/test_backup_tool_pinning.py` | R-14 — 22 tests. |
| `backend/tests/test_backup_pooler_prefilter.py` | R-10 — 15 tests. |
| `backend/tests/conftest.py` | CI — the shared required-tool mechanism. |
| `docs/BACKUP_R12_IMPLEMENTATION_REPORT.md` | R-12 report. |
| `docs/BACKUP_R14_R10_IMPLEMENTATION_REPORT.md` | R-14/R-10 report. |
| `docs/BACKUP_CI_IMPLEMENTATION_REPORT.md` | CI report. |
| `docs/BACKUP_SECURITY_REMEDIATION_PLAN.md` | The approved plan. |
| `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` | The review, with the R-10 Resolution note. |

### Modified

| File | Item | Change |
|---|---|---|
| `backend/app/backup/pipeline.py` | R-12 | `_run_pg_dump` takes `dbname` and `env`; the restore uses one `connection_arguments` context for both `pg_restore --list` and the restore. |
| `backend/app/backup/tools.py` | R-12, R-14 | `merged_environment` (R-12); the version pin, `version_key`, `parse_version_text`, `_version_dir_matches`, `_posix_client_matches_version` (R-14). |
| `backend/app/backup/guard.py` | R-10 | The rename, the rewritten docstring, the call-site comment, the reworded refusal message. **No behaviour change.** |
| `backend/app/config.py` | R-14 | `backup_pg_client_version`. |
| `backend/app/backup/cli.py` | R-14 | The pin is passed to `resolve_tools`. |
| `.github/workflows/backend-tests.yml` | CI | Three jobs; pinned checksum-verified `age`; the pinned PostgreSQL client; the required-tool environment; the POSIX permission job; the Windows job; the pass-count floor; the `PIPESTATUS` fix. |
| `backend/tests/test_backup_secure_temp.py` | CI | The age lookups and keygen blocks use the shared helpers. |
| `backend/tests/test_backup_cli_pg.py` | CI | The `age_executable` fixture uses the shared helper. |
| `backend/tests/test_backup_pipeline_pg.py` | CI, R-14 | The shared helpers; and the `find_postgres_tool` stub adapted to the new signature. |
| `backend/tests/test_backup_artifact_integrity.py` | CI | The shared helpers. |
| `backend/tests/test_backup_pg_version_and_names.py` | CI | The shared helpers and the five `pg_restore` lookups. |
| `backend/tests/test_backup_restore_guard_pg.py` | CI | The shared helpers. |
| `backend/.env.example` | R-12, R-14 | The credential mechanism; the client-version pin. |
| `docs/BACKUP_OPERATIONS.md` | R-12, R-14, R-10 | "The password never reaches the command line"; "Pinning the PostgreSQL client version"; "The backup target boundary". |
| `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` | R-10 | The "Resolution" note under R-10. |

### Unchanged but relevant

`backend/app/backup/securetemp.py`, `backend/app/admin/db_guard.py` and
`backend/migrations/guard.py` were **not** modified. The last two also
contain a `_is_pooled_host`, and were deliberately left alone — separate
subsystems, outside this plan's scope.

---

## 6. Test results across the sequence

| Point in the sequence | Result |
|---|---|
| After R-12 (backup suites) | 282 passed, 40 skipped |
| After R-12 (full backend suite) | 1044 passed, 407 skipped |
| After R-14/R-10 (focused suites) | 157 passed, 1 skipped |
| After R-14/R-10 (backup suites) | 376 passed, 49 skipped |
| After R-14/R-10 (full backend suite) | 1081 passed, 407 skipped |
| **After CI (backup suites, `age` present)** | **319 passed, 40 skipped** |
| **After CI (full backend suite)** | **1082 passed, 406 skipped** |

No test was removed and no test regressed at any point. The full-suite
count rose monotonically with each prompt's new tests: 1044 → 1081 → 1082.
The one-test difference in the last step is a test that used to skip and now
passes.

### The skips that remain, and where they are covered

| Skip reason | Count | Where it is exercised |
|---|---|---|
| `ASALA_TEST_DATABASE_URL is not set` | 38 | The `backend` CI job, which has a PostgreSQL service. |
| `POSIX permission bits only` | 2 | The `backup-posix-permissions` CI job, on Linux. |

**Every remaining skip is covered by a CI job.** That was the point of this
prompt.

---

## 7. Remaining risks

| # | Risk | Severity | Mitigation |
|---|---|---|---|
| 1 | **The workflow has never run on GitHub.** It was validated structurally and every command was checked against real local output, but the PGDG apt step and the Windows PowerShell `age` install have not executed on a runner. | Medium | Both fail loudly rather than silently. Watch the first push. |
| 2 | The POSIX `0600` guarantee is asserted only on POSIX; the two mode assertions skip on Windows. | Low | Covered by the dedicated Linux job — but only once that job has run. |
| 3 | A pooled target on the allow-list relies on `current_database()` alone. | Low | Documented in the guard docstring, the operations doc and the review's Resolution note. No technical pooler detection exists in libpq. |
| 4 | The pass-count floor is a maintenance obligation. | Informational | Set at 250 against an observed 319, with a comment asking for deliberate updates. |
| 5 | The PGDG repository or key may move. | Low | The install step fails loudly rather than silently using a different client. |
| 6 | The password still originates from the operator's environment. | Low | R-12 changes the *process arguments* only; that is its scope. |
| 7 | The `.pgpass` escaping rules are subtle. | Low | Dedicated escaping tests, including the wildcard-password case, plus mutation testing. |
| 8 | A Unix-socket target may keep the password in the argv. | Low | Open Question 3 in the plan; the recommendation is to refuse. Not implemented in this sequence. |

### Not implemented, deliberately

| Item | Why |
|---|---|
| A Unix-socket target refusal (Open Question 3) | Outside the four approved items. The recommendation is to refuse. |
| A `schedule` trigger for a weekly backup run | The instruction was not to activate any scheduled workflow. The workflow runs on `push` and `pull_request` only. |
| `ASALA_BACKUP_REQUIRE_TOOLS` extended to the `pg` marker | The mechanism exists; wiring it to the database marker would change what a missing database does, which is outside this sequence. |

---

## 8. Boundaries observed

- **No remote database was connected to.** No Neon or other remote host. The
  local PostgreSQL 18.4 client was used only to characterise libpq's own
  authentication behaviour and to verify the version pin.
- **No migrations were run**, no key was generated, no production backup or
  restore was performed, nothing was deployed.
- **Nothing was committed, pushed or merged.** Every change is in the working
  tree.
- **No application or business logic was modified.** The CI work touches only
  the workflow and the test files; the R-12/R-14/R-10 work touches only the
  backup subsystem.
- **No paid runner, paid service or scheduled workflow was added.** The
  Windows job uses the public `windows-latest` runner.
- **`backend/migrations/guard.py` and `backend/app/admin/db_guard.py` were
  not touched**, although they contain a same-named helper.

---

## 9. Where to read next

| Document | Covers |
|---|---|
| `docs/BACKUP_SECURITY_REMEDIATION_PLAN.md` | The approved plan, the measurements, and the open questions. |
| `docs/BACKUP_R12_IMPLEMENTATION_REPORT.md` | R-12 in detail: the mechanism, the escaping rules, mutation testing. |
| `docs/BACKUP_R14_R10_IMPLEMENTATION_REPORT.md` | R-14 and R-10 in detail: the pin rules, the boundary analysis, the rename. |
| `docs/BACKUP_CI_IMPLEMENTATION_REPORT.md` | The CI work: the three jobs, the required-tool mechanism, the verification. |
| `docs/BACKUP_OPERATIONS.md` | The operator-facing behaviour. |
| `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` | The original review, with the R-10 Resolution note. |
