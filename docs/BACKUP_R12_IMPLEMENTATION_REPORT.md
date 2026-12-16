# R-12 Implementation Report — database passwords removed from `pg_dump` / `pg_restore` argument vectors

**Scope:** R-12 only, from `docs/BACKUP_SECURITY_REMEDIATION_PLAN.md`.
**Status:** Complete and locally verified on Windows (`c:\dev\ASALA`).
**Date of report:** 2026-12-15.

---

## 1. The problem R-12 addressed

The backup pipeline invoked the PostgreSQL client tools with the full connection
URL on the command line:

```
pg_dump <url-with-password> ...
pg_restore <url-with-password> ...
```

On Linux and macOS the full argument vector of a process is readable by any
local user through `/proc/<pid>/cmdline` and by the `ps` command. On Windows it
is readable through the process command line and through the security audit
log. The database password was therefore exposed to every local account on the
machine for the lifetime of the dump or restore, and it also landed in shell
history, in any process listing, and in any crash or diagnostic capture that
included the command line.

R-12 removes the password from the argument vector entirely.

---

## 2. The design that was implemented

The mechanism chosen is libpq's own password file, the `.pgpass` format,
selected through the `PGPASSFILE` environment variable. It is the same
mechanism libpq itself uses for its default `~/.pgpass`, and it was chosen
because:

- the password travels to the client tool through the **environment**, not
  through `argv`;
- libpq reads the file itself, so the client tool never receives the password
  as an argument, a flag, or a value it must echo;
- the file can be created inside the backup's already-existing private work
  directory, so it inherits the existing temporary-file protections.

The shape of the change:

```
backup work directory (already private)
├── ...                        existing backup artefacts
└── .pgpass                    NEW: written here, mode 0600 / restricted ACL
                                PGPASSFILE=<abs path> is exported to the child
                                process only
```

The credential file is created inside the operation's existing private work
directory, so no new temporary-directory mechanism was introduced and no
additional exposure window was opened.

### 2.1 Connection string handling

`pgconn.py` parses the operator-supplied URL with SQLAlchemy's own URL
parser rather than with string surgery, strips the SQLAlchemy-only driver
prefix (`postgresql+psycopg://` → `postgresql://`) so the URL is acceptable to
the libpq-based client tools, and then produces two separate things:

1. a **passwordless** connection string used on the command line, and
2. the credential fields needed to write the `.pgpass` file.

The original URL — password-bearing — is never passed to a subprocess.

### 2.2 Refusal of the hostless password URL

A URL that carries a password but no host (for example
`postgresql://:secret@/dbname`) cannot be represented in a `.pgpass` file,
because a `.pgpass` line always begins with a host field and a hostless URL
has none. Rather than silently dropping the password and producing a
connection that will fail confusingly later, `pgconn.py` **refuses** such a
URL with a clear error. The error message names the problem, not the secret.

This refusal is a hard boundary, not a fallback: the alternative would have
been to put the password back on the command line, which is exactly what R-12
exists to prevent.

### 2.3 `.pgpass` escaping

PostgreSQL's `.pgpass` format is documented in the libpq manual, in
**32.16 The Password File** (`libpq-pgpass.html`). It states the rules
directly:

> Each of the first four fields can be a literal value, or `*`, which matches
> anything. […] If an entry needs to contain `:` or `\`, escape this character
> with `\`.

Three rules follow from that text, and they are the rules this implementation
applies:

1. **The `:` and `\` escape applies to every field, including the password.**
   The manual says "if an entry needs to contain `:` or `\`", where an *entry*
   is a whole line. A `:` in the password is escaped with a backslash exactly
   as a `:` in the host is. Leaving it unescaped would be the bug, not the
   safe choice: the password is the **remainder of the line after the last
   unescaped colon**, so an unescaped `:` inside it splits the password at the
   wrong place and the wrong value is sent to the server.
2. **`*` is a wildcard only in the first four fields** (host, port, database,
   username). In the password field `*` is an ordinary literal character.
3. **A `\` is escaped in every field too.** A literal backslash in a password
   is written `\\`, because libpq de-escapes the field after splitting it.

The implementation therefore uses two distinct escaping helpers:

- `escape_passfile_field` — for the matched fields: escapes `\` and `:`. It
  deliberately leaves `*` **unescaped**, because `*` is the wildcard
  character there and escaping it would change a literal `*` in a host or
  database name into a wildcard match.
- `escape_passfile_password` — for the password: escapes `\` and `:`. It
  leaves `*` literal, because in the password field `*` has no wildcard
  meaning.

| Input | In a matched field | In the password |
|---|---|---|
| `:` | `\:`, escaped | `\:`, escaped |
| `\` | `\\`, escaped | `\\`, escaped |
| `*` | `*`, left literal (it is the wildcard) | `*`, left literal |

The net effect is that a password containing `:`, `\` or `*` is handled
**literally**: it cannot be truncated at the wrong colon, and it cannot
silently become a wildcard field.

> **Correction.** An earlier version of this section stated the opposite
> rule for the password field — that a `:` there "must not be escaped" — and
> claimed that `*` is escaped in the matched fields. Both statements were
> wrong, and the `fe-connect.c` provenance claimed for them was not real. The
> code was correct throughout; only this description was wrong. The rules
> above are the upstream-documented ones, and `backend/tests/test_backup_pgconn.py`
> pins each of them.

The net effect is that a password containing `:`, `\` or `*` is handled
**literally**, and cannot accidentally become a wildcard field or be silently
truncated at the wrong colon.

### 2.4 Permissions

- **Unix:** the file is created with mode `0600`. libpq refuses to read a
  `.pgpass` file whose mode grants group or world access, so `0600` is not
  merely good hygiene — it is what makes the file usable at all.
- **Windows:** libpq does not apply POSIX mode checks on Windows; it relies
  on the protection of the containing directory. The file is therefore created
  inside the backup's private work directory, whose ACLs are already
  restricted, and the file itself is additionally created with a restricted
  ACL via the existing `securetemp` helper.

### 2.5 Environment merging

`PGPASSFILE` must reach the child process, but the existing environment must
not be thrown away — on Windows the child needs `PATH`, `SYSTEMROOT`, `TEMP`
and friends to run at all.

`tools.merged_environment(*, extra=None)` was added to build the child
environment by **copying** `os.environ` and applying the extra variables on
top. The inherited variables are preserved; `PGPASSFILE` is added; and
nothing is removed. The same merged environment is used for `pg_dump`,
`pg_restore --list` and `pg_restore`, so all three see the same credential
file and the same `PATH`.

### 2.6 Cleanup on every exit path

The credential file is deleted in a `finally` block, so it is removed on:

- success,
- a handled failure (a non-zero exit from the tool),
- an exception (including `KeyboardInterrupt` and `SystemExit`),
- and the `pg_restore --list` failure path, which is a separate call site.

Deletion happens **before** the file could outlive the operation, and it
happens even when the tool exits non-zero. The restore path was implemented so
that a single credential context covers both `pg_restore --list` and the
restore itself, so there is one window in which the file exists and one
cleanup point for the whole restore.

### 2.7 Logging

Nothing in the implementation logs the password, the contents of the
credential file, or a full credential-bearing URL. The connection string that
appears in any log or error is the **passwordless** one. Refusal messages
name the class of problem (for example "a URL that carries a password but no
host") and never the secret itself.

---

## 3. Changed and added files

### 3.1 New source file

| File | Purpose |
|---|---|
| `backend/app/backup/pgconn.py` | Parses the operator URL, produces the passwordless connection string, writes and deletes the private `.pgpass` file, exposes `PGPASSFILE` to the child process, refuses hostless password URLs. |

### 3.2 Modified source files

| File | Change |
|---|---|
| `backend/app/backup/pipeline.py` | `_run_pg_dump` now takes `dbname` and `env` instead of a raw URL. Backup uses `connection_arguments`. Restore uses one `connection_arguments` context for both `pg_restore --list` and `pg_restore`, sharing one merged environment. The unused `_restore_url` helper was removed. |
| `backend/app/backup/tools.py` | Added `merged_environment(*, extra=None)`, which copies the inherited environment and layers extra variables on top. |

### 3.3 New tests

| File | Coverage |
|---|---|
| `backend/tests/test_backup_pgconn.py` | Password absence from argv and from the environment; `PGPASSFILE` supplied to the child; URL parsing including the SQLAlchemy driver prefix; hostless-password-URL refusal; `.pgpass` structure and field escaping; `.pgpass` password escaping for `:`, `\` and `*`; IPv6 hosts; file permissions (POSIX) and Windows ACL behaviour; cleanup after success, failure, exception and interruption; environment merging. |
| `backend/tests/test_backup_pipeline_argv.py` | Pipeline-level proof that the real subprocess invocation carries no password in `argv`, that `PGPASSFILE` is present in the child environment, and that the credential file does not survive the operation. |

### 3.4 Documentation

| File | Change |
|---|---|
| `backend/.env.example` | Documents the credential mechanism: that the password is taken from the operator URL and moved into a private `.pgpass` file inside the work directory, that `PGPASSFILE` is exported to the child process only, that the file mode is `0600` on Unix, that Windows relies on the directory DACL, and that the file is deleted when the operation ends. |
| `docs/BACKUP_OPERATIONS.md` | New section "The password never reaches the command line", describing the mechanism, the file's location, mode, lifetime, and the escaping rules. The restore prerequisites section now states that the restore uses the same credential mechanism as the backup. |
| `docs/BACKUP_SECURITY_REMEDIATION_PLAN.md` | The approved plan this implementation follows. |

---

## 4. Test results

### 4.1 New and directly related suites

| Suite | Result |
|---|---|
| `tests/test_backup_pgconn.py` | 44 passed |
| `tests/test_backup_pipeline_argv.py` | 11 passed |
| Combined related suites | **56 passed, 2 skipped** |

The two skips are POSIX permission-mode assertions. On Windows the POSIX
mode bits are not meaningful, so those assertions cannot be evaluated and
are skipped rather than silently passed. See §6.

### 4.2 Full backup-related suite

```
pytest tests -q -k "backup or pgconn or pgpass or pipeline"
282 passed, 40 skipped, 1129 deselected, 1 warning in 49.89s
```

### 4.3 Full backend suite

```
pytest tests -q
1044 passed, 407 skipped, 5 warnings in 54.69s
```

No test in the repository regressed. The 407 skips are the repository's
pre-existing platform- and environment-gated tests (PostgreSQL-backed
integration suites, POSIX-only permission checks, and optional-tool suites).

---

## 5. Mutation testing

The new code was subjected to mutation testing to confirm the tests actually
detect regressions rather than merely passing. Each mutation was injected
into the implementation, the suite was run, and the mutation was reverted.
A mutation that survives indicates a test that proves nothing.

| Mutation | Tests failed | Verdict |
|---|---|---|
| Restore the raw password-bearing URL into `argv` | 3 | detected |
| Remove `PGPASSFILE` from the child environment | 3 | detected |
| Remove the credential-file cleanup | 5 | detected |
| Drop the matched-field escaping (no `:` / `\` escaping in matched fields) | 4 | detected |
| Incorrectly escape `*` inside matched fields | 1 | detected |
| Move the credential file from the private work directory to a shared location | 31 | detected |

The last mutation is the most valuable: it shows the suite genuinely proves
the credential file lives inside the operation's private work directory, not
merely that *a* file with the right contents exists somewhere.

A `chmod(0o644)` mutation was also attempted — that is, weakening the
credential file's mode. It was **not** observable on Windows, because POSIX
mode bits carry no meaning there. The POSIX-only assertions were therefore
kept but made explicitly conditional on a POSIX platform, and this limitation
is recorded in §6 rather than papered over.

The temporary mutation harness and its pristine-copy files were removed
afterwards; the final clean run in §4 reflects the committed state of the
source.

---

## 6. Limitations and caveats

1. **POSIX permission mode is verified only on a POSIX runner.** On Windows
   the `0600` guarantee is expressed as a restricted ACL plus the private
   parent directory, because POSIX mode bits are not meaningful there. The
   two POSIX-mode assertions are skipped on Windows and must be exercised on a
   Linux runner (see §7) before the Unix guarantee can be called verified.

2. **libpq's own file-mode check is Unix-only.** On Windows libpq does not
   reject a group/world-readable `.pgpass`; it trusts the containing
   directory. This is a property of libpq, not of this implementation, but it
   is the reason the file is placed inside the existing private work
   directory rather than in a shared location on any platform.

3. **A service file remains an alternative.** PostgreSQL's `pg_service.conf`
   service-file mechanism was confirmed to work locally as well. It was not
   selected because the service file is a persistent, operator-managed
   artefact, whereas the backup needs a credential that exists only for the
   duration of one operation and is destroyed afterwards.

4. **The password still exists in the operator's environment.** The URL is
   read from the environment or configuration. R-12 removes the password from
   the *process arguments*; it does not change how the operator supplies it.

5. **The password is briefly in the process environment of the child.** This
   is inherent to `PGPASSFILE`: the child receives a path, not the secret, so
   the secret itself does not appear in the child's environment. The path does,
   and that path is meaningless without the file, which is deleted on exit.

6. **No remote database was contacted.** All verification used the local
   PostgreSQL 18.4 client and a local server for the `pg_dump` authentication
   probe. No Neon or other remote host was connected to, no migration was
   run, and no application or business logic was modified.

7. **Out of scope by instruction.** R-14 (PostgreSQL client version and path
   pinning), R-10 (pooled-host detection and the security boundary) and CI
   configuration were **not** touched by this change.

---

## 7. Recommended follow-up

- Run the two skipped POSIX permission-mode assertions on a Linux CI runner
  so the Unix `0600` guarantee is genuinely exercised rather than skipped.
- Implement R-14 (explicit PostgreSQL client version and path pinning).
- Perform the R-10 documentation and rename work, keeping the boundary
  accurate: hostname matching is a pre-filter, allow-lists and
  forbidden-host checks are the pre-connection boundary, and the connected
  `current_database()` verification is the authoritative identity boundary.
- Update CI to install a pinned `age` version and to fail if age-dependent
  tests skip, and to verify secure temporary-file permissions on Linux/POSIX.

---

## 8. Git status

No commit, push, or deploy was performed, as instructed. Working tree at the
time of writing:

```
 M README.md
 M backend/.env.example
 M backend/app/config.py
 M docs/BACKUP_OPERATIONS.md
?? backend/app/backup/
?? backend/tests/test_backup_artifact_integrity.py
?? backend/tests/test_backup_cli_pg.py
?? backend/tests/test_backup_guard.py
?? backend/tests/test_backup_pg_version_and_names.py
?? backend/tests/test_backup_pgconn.py
?? backend/tests/test_backup_pipeline_argv.py
?? backend/tests/test_backup_pipeline_pg.py
?? backend/tests/test_backup_restore_guard_pg.py
?? backend/tests/test_backup_secure_temp.py
?? docs/BACKUP_SECURITY_REMEDIATION_PLAN.md
?? docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md
?? docs/BACKUP_R12_IMPLEMENTATION_REPORT.md
```

The `backend/app/backup/` directory and the backup test files are untracked
because the backup subsystem as a whole is still uncommitted work; the R-12
changes sit inside that untracked tree alongside the pre-existing backup
implementation. `README.md`, `backend/app/config.py` and
`backend/.env.example` carry changes that predate this task and were left
untouched by R-12 except for the documented `.env.example` addition.
