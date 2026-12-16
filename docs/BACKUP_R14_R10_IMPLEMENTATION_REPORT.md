# R-14 and R-10 Implementation Report

**Scope:** R-14 (PostgreSQL client version pinning) and R-10 (pooled-host
detection: accurate documentation and helper rename), from
`docs/BACKUP_SECURITY_REMEDIATION_PLAN.md` sections 3 and 4.
**Status:** Complete and locally verified on Windows (`c:\dev\ASALA`).
**R-12:** preserved unchanged. No R-12 implementation file was modified.

---

## 1. Summary

| Item | What it was | What it is now |
|---|---|---|
| **R-14** | The PostgreSQL client was discovered by taking the **highest** version installed, while the docstring falsely claimed this meant "the tool that matches the server". | An **opt-in** version pin, `ASALA_BACKUP_PG_CLIENT_VERSION`, selects a specific major release line. A pinned version that is not installed is a **refusal**, never a fallback. The default (newest wins) is unchanged. |
| **R-10** | The pooled-host check was implemented and *documented* as a security control. The code's own comments and the review text implied a guarantee it does not provide. | The same check, renamed `_is_pooled_host` → `_looks_like_a_pooled_host_name`, with the guard's docstring and the operations doc rewritten to state the **real** boundary (the allow-lists plus the connected identity check). **No behaviour change.** |

Both items are, by the plan's own classification, **reliability and
documentation** work — not security fixes. R-14's worst outcome is a clear
refusal at restore time, and R-11 already converts a version-drift failure
into exactly that. R-10 was never exploitable.

---

## 2. R-14 — PostgreSQL client version pinning

### 2.1 The defect that was fixed

The old `find_postgres_tool` scanned the Windows install root
(`C:\Program Files\PostgreSQL\<version>\bin`) and took the highest version:

```python
newest = max(found, key=version_key)
```

Its docstring claimed this meant "the tool that matches the server is the
one that is found". That claim was false: it selected the newest *client*
installed, which is not necessarily the client that matches the *server*. On
a machine with PostgreSQL 16 and 18 both installed, backing up a 16 server,
the tool silently used the 18 client.

On this development host only one client is installed (`PostgreSQL\18` →
`pg_dump 18.4`) and the local server is also 18.4, so the defect was
invisible here — which is exactly why it needed an explicit test rather than
an observation.

### 2.2 The design

**A new setting, `ASALA_BACKUP_PG_CLIENT_VERSION`**, names a major version
(`16`). Pinning is **strictly opt-in**: with the setting empty, the
newest-installed client wins, exactly as before. Making the pin mandatory,
or making "no version found" a refusal by default, would break every
existing install that relies on discovery.

The resolution order for each PostgreSQL tool is now:

1. the configured absolute path (`ASALA_BACKUP_PG_DUMP_BIN` /
   `ASALA_BACKUP_PG_RESTORE_BIN`) — **always wins**;
2. the discovered client, honouring the version pin;
3. `PATH` via `shutil.which` — only when no pin is set.

**A pin is a refusal, never a fallback.** If the pinned version is not
installed, the tool is not found and the run is refused. A silent fallback
would defeat the entire point of pinning, because the operator would
believe they had pinned the client and would not have.

**The pin applies to both tools.** A backup taken with `pg_dump` 16 and
restored with `pg_restore` 18 would pass the R-11 compatibility check (18 ≥
16) and would still surprise the operator. Pinning both removes that class
of problem entirely.

### 2.3 Details that matter

| Decision | Reason |
|---|---|
| The pin names a **major** version, so `PostgreSQL\16.2` satisfies a pin of `16` | The operator remembers `16`, not `16.2`. Both are the same release line. |
| The version comparison is **numeric** | `18.10` must sort **above** `18.4`. A textual sort would pick `18.4` and then use the wrong client. `version_key` is now a module-level helper so the rule is testable on its own. |
| A directory that is not a version (`PostgreSQL\dev`) is **skipped** | It must not crash the scan, and it must never satisfy a pin. `parse_version_text` returns `None` for it. |
| An **unparseable** pin is a refusal | An unparseable pin must not be treated as "no pin", which would run an arbitrary client. |
| A **blank or whitespace** pin is the same as no pin | An empty setting is the documented default and must not refuse everything. |
| On **POSIX** the pin is honoured only if the resolved client reports that version | There is no version directory to scan on Linux. A pin that cannot be verified must not become a silent no-op, so a mismatching client is a refusal, not a warning. |
| The configured path wins over the pin | The pin is a fallback-**order** change, not an override. A deliberately configured path is the operator's explicit choice. |

### 2.4 Files changed

| File | Change |
|---|---|
| `backend/app/backup/tools.py` | `find_postgres_tool(name, *, version=None)`; `resolve_tools(..., pg_client_version=None)` forwarded to both PostgreSQL tools; `version_key` and `parse_version_text` promoted to module level; `_version_dir_matches` and `_posix_client_matches_version` added; the module docstring documents the pin. |
| `backend/app/config.py` | Added `backup_pg_client_version: str = ""` with the comment explaining the refusal rule. |
| `backend/app/backup/cli.py` | `_resolve_tools` passes `settings.backup_pg_client_version`. |
| `backend/.env.example` | `ASALA_BACKUP_PG_CLIENT_VERSION` documented, empty by default, with the refusal rule and the numeric-comparison rule spelled out, and a note that a configured path wins over the pin. |
| `docs/BACKUP_OPERATIONS.md` | New subsection "Pinning the PostgreSQL client version" with the rule table; the tools table now says the newest wins *unless a version pin is set*; the configuration table gained the new setting. |

### 2.5 Tests

New file `backend/tests/test_backup_tool_pinning.py` — **no database and no
PostgreSQL installation required**. It builds a fake
`<root>/PostgreSQL/<version>/bin/<tool>.exe` layout in a temporary directory
and points the discovery at it.

| Test | Proves |
|---|---|
| `test_the_version_key_is_numeric` | `18.10` sorts above `18.4`. |
| `test_a_non_numeric_directory_name_is_not_a_version` | `dev`, `16.x`, `16beta` are not versions. |
| `test_no_pin_keeps_the_newest_version` | **Backward compatibility** — with no pin the newest still wins. |
| `test_no_pin_still_finds_a_single_install` | The ordinary single-install case still works. |
| `test_no_pin_keeps_the_newest_across_two_roots` | The x86 root is scanned too. |
| `test_a_pinned_version_selects_that_version` | With 16 and 18 present, the pin picks 16. |
| `test_a_pinned_version_selects_a_patch_release_of_the_same_major` | `16.2` satisfies a pin of `16`. |
| `test_a_pinned_version_that_is_not_installed_is_refused` | The result is `None` — **never** a fallback. |
| `test_a_pinned_version_does_not_fall_back_to_path` | With a pin and no matching install, `PATH` is not used as a silent fallback. |
| `test_an_unparseable_pin_is_a_refusal` | A bad pin refuses rather than being ignored. |
| `test_a_blank_pin_is_the_same_as_no_pin` | An empty setting does not refuse everything. |
| `test_a_non_numeric_directory_does_not_crash_the_scan` | A stray `PostgreSQL\dev` is skipped. |
| `test_a_pinned_version_ignores_the_non_numeric_directory` | `dev` never satisfies a pin. |
| `test_the_configured_path_still_wins_over_the_pin` | An explicit path is used as-is. |
| `test_the_configured_path_still_wins_even_when_it_is_not_a_version` | An explicit path gets no version check. |
| `test_the_version_pin_is_applied_to_both_tools` | `resolve_tools(pg_client_version="16")` gives both tools from 16. |
| `test_the_pin_makes_a_missing_version_a_refusal` | The run is refused, not silently changed. |
| `test_without_a_pin_the_tools_are_still_resolved` | The default path is unchanged. |
| `test_on_posix_a_pin_is_honoured_only_by_a_matching_client` | POSIX pinning checks the reported version. |
| `test_on_posix_an_unverifiable_client_does_not_satisfy_the_pin` | An unverifiable client does not satisfy a pin. |
| `test_on_posix_without_a_pin_the_path_is_used` | POSIX default behaviour is unchanged. |

**Result: 22 passed.**

---

## 3. R-10 — pooled-host detection: the pre-filter, and the real boundary

### 3.1 What the measurement actually showed

The original review said the pooled-host check "is bypassable by naming".
The plan measured that claim precisely, and the answer is more interesting
than the review implied.

The check is a substring test on the host name:

```python
lowered = host.lower()
return "-pooler" in lowered or "pooler" in lowered
```

Measured behaviour, with no connection attempted:

| Host | Name check fires | Outcome |
|---|---|---|
| `pgbouncer.internal` | **No** | Admitted **only** because it is on the allow-list |
| `pool.prod.internal` | **No** | Admitted **only** because it is on the allow-list |
| `poo.ler.example.com` | **No** | Admitted **only** because it is on the allow-list |
| `db.example-pooler.com` | Yes | Refused early |

So the review was **correct** that the name check misses poolers whose
names lack the substring. But that is **not a bypass**, because the name
check is not the control. The guard has several layers, and the name check
is only the first of them. A pooled host that is *not* on the allow-list is
refused by the allow-list. A pooled host that *is* on the allow-list was
admitted by a deliberate operator decision — and the name check could be
deleted entirely without changing the outcome for that host.

**The finding is therefore the opposite of "bypassable by naming":** the
name check adds **nothing** to the protection of a pooled target beyond
what the allow-list already provides. R-10 was a **documentation** gap —
the code's own comments treated the check as a security control, and it is
not one.

### 3.2 The real boundary, as now documented

The boundary is a **pair**, and a backup or restore may only proceed when
**both** hold:

1. **The allow-lists** — the operator's explicit, per-host, per-database
   decision. An empty allow-list refuses everything. This is the
   *operator intent* control.
2. **The connected identity check** (`verify_connected_database`) — the
   live proof that `current_database()` equals the configured database
   name. This is the *technical* control.

The pooled-host name check is a **third, redundant layer**: a heuristic on a
name, and defence in depth.

### 3.3 The one genuine residual limitation, stated honestly

For a host on the allow-list, the identity check is the only remaining
guarantee. On a pooler in **transaction-pooling mode**, `current_database()`
returns the name of whatever database the pooled backend happens to be
serving — which may match the expected name and still not prove which
database the dump actually came from.

This is a limitation of the **identity check**, not of the name check, and
the name check cannot fix it — it only happens to catch two of the possible
names. **No technical pooler detection was attempted**, deliberately:
there is no reliable portable way for a client to ask libpq "am I behind a
pooler?", because PgBouncer does not advertise itself and `SHOW POOLS`
requires pooler credentials. A half-working detection would create a false
sense of assurance, which is worse than an honest pre-filter.

### 3.4 What was changed — and what was deliberately not

**Changed:**

- The helper was renamed `_is_pooled_host` → **`_looks_like_a_pooled_host_name`**,
  so the name says what it does and nobody later "simplifies" it into a real
  control or removes it believing it is load-bearing.
- The guard's module docstring was rewritten to state the real boundary
  explicitly, to name the allow-lists and `verify_connected_database` as the
  authoritative controls, to describe the pooled check as a defence-in-depth
  pre-filter, and to record the residual limitation.
- The call site carries a comment naming the allow-lists and the identity
  check as the controls, and saying why the check stays.
- The refusal message was reworded from "**is** a pooled host" to "**looks
  like** a pooled host", and it now states that this is a check on the
  host's name and not proof that the target is a pooler. The wording must
  not claim a guarantee it cannot make.
- `docs/BACKUP_OPERATIONS.md` gained a subsection, "The backup target
  boundary", stating the two authoritative controls, the pre-filter's real
  role, the measured table, the residual limitation, and explicitly what is
  **not** claimed.
- `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` gained a "Resolution"
  note under R-10 that supersedes the original wording and points at the
  plan, so a later reader does not take the original framing as the final
  position.

**Deliberately NOT changed:**

- The check itself still fires and still refuses. Removing it would be a
  **regression** in convenience and in the "refuse the obvious mistake
  early" property that the guard's ordering is built around.
- **No behaviour change.** The same hosts are refused as before, and the
  existing guard tests all still pass unchanged.

### 3.5 Files changed

| File | Change |
|---|---|
| `backend/app/backup/guard.py` | Rename; module docstring rewritten to state the real boundary, the pre-filter's role and the residual limitation; call-site comment; reworded refusal message. **No behaviour change.** |
| `docs/BACKUP_OPERATIONS.md` | New subsection "The backup target boundary". |
| `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` | "Resolution" note under R-10. |

`backend/app/admin/db_guard.py` and `backend/migrations/guard.py` also
contain a `_is_pooled_host`, and were **not** touched — they are separate
subsystems and out of scope for this plan.

### 3.6 Tests

New file `backend/tests/test_backup_pooler_prefilter.py` — **no database
required**:

| Test | Proves |
|---|---|
| `test_a_pooled_host_name_is_refused_early` | `db.example-pooler.com` is refused, and refused **before any connection** — proved by a spy on `create_engine`. |
| `test_a_host_name_with_pooler_inside_it_is_refused` | The check fires on the `pooler` substring. |
| `test_a_neon_shaped_host_is_refused` | `.neon.tech` is refused. |
| `test_a_render_shaped_host_is_refused` | `.onrender.com` is refused. |
| **`test_the_prefilter_is_not_the_boundary`** | **The central test.** A host that is neither named "pooler" nor remote (`pgbouncer.internal`) is **admitted** when it is on the allow-list — proving the name check is not the control and the allow-list is. |
| `test_a_pooled_host_that_is_not_on_the_allow_list_is_refused` | The allow-list refuses it whatever it is called. |
| `test_a_pooled_host_on_the_allow_list_is_refused_by_its_name` | The pre-filter still stops an allow-listed pooled host — the defence-in-depth property, deliberately kept. |
| `test_an_empty_allow_list_refuses_everything` | Both allow-lists empty → refused. |
| `test_the_database_name_must_be_listed` | A listed host with an unlisted database is refused. |
| `test_the_refusal_message_names_the_prefilter_as_a_name_check` | The wording matches the real guarantee. |
| `test_the_function_name_no_longer_implies_a_security_guarantee` | The old name is gone; the new one exists. |
| `test_the_prefilter_still_refuses_a_name_it_recognises` | The rename changed no matching behaviour. |
| `test_the_module_docstring_names_the_two_authoritative_controls` | The docstring cannot imply the name check is a control. |
| `test_the_module_docstring_states_the_residual_limitation` | A future reader learns the limitation from the docstring. |
| `test_no_refusal_message_carries_a_secret` | The reworded message still leaks nothing. |

**Result: 15 passed.** The pre-existing `tests/test_backup_guard.py` passes
**unchanged** (15 passed), which is the direct evidence that R-10 introduced
no behaviour change.

---

## 4. Test results

### 4.1 Focused suites

```
pytest tests/test_backup_tool_pinning.py tests/test_backup_pooler_prefilter.py \
       tests/test_backup_guard.py tests/test_backup_pg_version_and_names.py -q
157 passed, 1 skipped in 2.06s
```

### 4.2 Backup-related regression suite

```
pytest tests -q -k "backup or pgconn or pgpass or pipeline or guard or pinning"
376 passed, 49 skipped, 1063 deselected, 2 warnings in 50.29s
```

### 4.3 Full backend suite

```
pytest tests -q
1081 passed, 407 skipped, 5 warnings in 57.63s
```

The count rose from 1044 to 1081 — exactly the 37 new tests (22 for R-14,
15 for R-10) — with no test removed and no test broken.

### 4.4 One pre-existing test had to be updated

`tests/test_backup_pipeline_pg.py::test_a_program_that_is_not_on_path_at_all_is_refused`
monkeypatched `find_postgres_tool` with a zero-argument lambda:

```python
monkeypatch.setattr(tools_module, "find_postgres_tool", lambda name: None)
```

`resolve_tools` now calls the discoverer with the `version` keyword, so the
stub was updated to `lambda name, **_kwargs: None`. **The behaviour under
test is unchanged** — nothing configured and nothing on `PATH` — and the
assertion was not touched. This is a signature adaptation, not a weakening.

---

## 5. Limitations and caveats

1. **The R-14 pin was verified against a fake install tree, not against two
   real PostgreSQL installations.** The test builds a
   `PostgreSQL\<version>\bin` layout in a temporary directory and points
   the discovery at it. This is the only way to exercise "16 and 18 are both
   installed" on a host that has one client. The real discovery path,
   the real `pg_dump --version` parsing and the real POSIX branch are
   covered by separate tests.

2. **The POSIX branch of the pin is unit-tested with a stubbed
   `tool_version`.** The behaviour it encodes — a pin is honoured only if
   the client reports that version — is correct and asserted, but it has not
   been exercised against a real Linux client on a real Linux host in this
   work. CI on `ubuntu-latest` will cover it once the CI work lands.

3. **R-14 does not change which client is used on this host.** The local
   machine has one client (18.4) and the local server is 18.4, so the pin
   is a no-op here unless it is set.

4. **The R-10 residual limitation is not fixed, by design.** A pooled host
   on the allow-list still relies on `current_database()` alone, and on a
   transaction-pooling proxy that name is not guaranteed to identify the
   database the dump came from. There is no portable technical detection
   available, and inventing one would be worse than documenting the gap.

5. **R-10 was never exploitable.** It requires an operator to explicitly
   allow-list a pooled host they believe to be a local development proxy —
   a configuration mistake, caught by a defence-in-depth layer, in a tool
   whose whole design is that the operator must explicitly authorise every
   host. The remediation is documentation and naming.

6. **No remote database was contacted.** No Neon or other remote host was
   connected to, no migration was run, no key was generated, and no
   application or business logic was modified.

7. **Out of scope by instruction.** CI configuration was **not** touched by
   this change; it is Prompt 3. R-12 was not modified.

8. **The `.env.example` edit was applied through a scripted write**, not the
   editor's edit tool, because the edit tool repeatedly reported a changed
   edit base for that file while the file itself was byte-stable on disk
   (verified by hash before and after). The result was read back and
   confirmed correct, and the helper script was deleted.

---

## 6. Changed-file list

### Added

| File | Purpose |
|---|---|
| `backend/tests/test_backup_tool_pinning.py` | R-14 — 22 tests, no database required. |
| `backend/tests/test_backup_pooler_prefilter.py` | R-10 — 15 tests, no database required. |
| `docs/BACKUP_R14_R10_IMPLEMENTATION_REPORT.md` | This report. |

### Modified

| File | Item |
|---|---|
| `backend/app/backup/tools.py` | R-14 — version pin, `version_key`, `parse_version_text`, `_version_dir_matches`, `_posix_client_matches_version`. |
| `backend/app/config.py` | R-14 — `backup_pg_client_version`. |
| `backend/app/backup/cli.py` | R-14 — the pin is passed through to `resolve_tools`. |
| `backend/app/backup/guard.py` | R-10 — rename, docstring, call-site comment, reworded refusal message. **No behaviour change.** |
| `backend/tests/test_backup_pipeline_pg.py` | Signature adaptation of an existing stub (behaviour unchanged). |
| `backend/.env.example` | R-14 — `ASALA_BACKUP_PG_CLIENT_VERSION` documented. |
| `docs/BACKUP_OPERATIONS.md` | R-14 and R-10 — the version-pin subsection, the configuration-table row, the tools-table correction, and "The backup target boundary". |
| `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` | R-10 — the "Resolution" note under R-10. |

### Unchanged but relevant

`backend/app/backup/pgconn.py`, `backend/app/backup/pipeline.py`,
`backend/app/backup/tools.py`'s `merged_environment`, and
`backend/app/backup/securetemp.py` are the R-12 implementation and were
**not** modified by this prompt. `backend/app/backup/tools.py` is the one
file touched by both items: R-14 changed it, and R-12's
`merged_environment` in the same file was left exactly as it was.

---

## 7. Recommended follow-up (Prompt 3)

- Install a pinned `age` version in CI, verify it, and set
  `ASALA_BACKUP_REQUIRE_AGE=1` so an age-dependent test **fails** rather
  than skips.
- Add a dedicated POSIX job so the `0o700`/`0o600` assertions actually run
  on Linux.
- Pin the CI PostgreSQL client to match the `postgres:16` service — this is
  now possible because R-14 landed, via `ASALA_BACKUP_PG_CLIENT_VERSION`.
- Print `pg_dump --version` / `pg_restore --version` in the CI log.
- Add a pass-count floor for the backup suites so a suite that turns into
  skips cannot merge green.
