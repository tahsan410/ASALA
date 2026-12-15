# ASALA Local Backup — Security & Reliability Remediation Plan

**Source review:** `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` (findings `R-01` … `R-15`).
**Scope of this plan:** `R-12`, `R-14`, `R-10`, and the CI coverage gap.
**Status:** plan only. **No file was modified while producing it.**

---

## 0. What this plan is, and what it is not

This document plans four pieces of work. It separates them into two classes
that must not be confused:

| Class | Meaning | Items |
|---|---|---|
| **Genuine security requirement** | A concrete exposure or a concrete verification gap that a reader of the code could reasonably believe is closed but is not. | R-12 (credential in the process table), CI age-skips (a security-relevant test never runs) |
| **Reliability / operability improvement** | The current behaviour is safe but unpredictable, or the defence is weaker than the documentation implies. | R-14 (client version selection), R-10 (pooler pre-filter) |

**R-12 is the only genuine security requirement in this plan.** The other three
are reliability items and a documentation-accuracy item. Section 9 states this
explicitly, with the reasoning, so that nobody later mistakes this plan for
evidence that R-14 or R-10 are vulnerabilities.

**No claim of exploitability is made for R-10.** Section 5 demonstrates the
exact behaviour of the pooler check and identifies what still stops a pooled
target. The honest finding is narrower than the review's wording suggested.

### Boundaries observed

- No database was contacted. The only database touched was the **local**
  PostgreSQL 18.4 instance on `127.0.0.1`, and only to characterise libpq's
  own authentication behaviour. No Neon, remote or pooled host was contacted.
- No migration was run. No key was generated. No credential value appears in
  this document.
- No deployment, commit, push, merge or PR.
- `backend/migrations/guard.py` was **not** read for modification purposes and
  is **not** in scope.

---

## 1. Current state, verified by reading the code

All four items were checked against the working tree before planning.

| Fact | Where | Verified |
|---|---|---|
| The connection string is passed as `--dbname <url>` to `pg_dump` | `backend/app/backup/pipeline.py:116` | read |
| The connection string is passed as `--dbname <url>` to `pg_restore` | `backend/app/backup/pipeline.py:683-684` | read |
| `pg_restore --list` takes no connection argument | `backend/app/backup/pipeline.py:668` | read |
| `subprocess.run` is called with an argument list, never `shell=True` | `pipeline.py:120`, `pipeline.py:687` | read |
| Tool output is captured and never echoed into the error | `pipeline.py:124-130`, `pipeline.py:688-693` | read |
| `find_postgres_tool` selects the **highest** version directory | `backend/app/backup/tools.py:145` | read |
| Windows discovery scans `C:\Program Files\PostgreSQL\*` | `backend/app/backup/tools.py:119-132` | read |
| The pooler check is a substring match on the hostname | `backend/app/backup/guard.py:97-99` | read |
| The allow-lists are checked **before** any connection | `guard.py:157-179` | read |
| `verify_connected_database` compares live `current_database()` to the expected name | `guard.py:184-201` | read |
| Secure temp: directory `0o700`, file `0o600`, applied at creation | `backend/app/backup/securetemp.py:135`, `:167` | read |
| Windows DACL reduction via `icacls` | `securetemp.py:79-104` | read |
| CI runs on `ubuntu-latest` with `postgres:16`, and **installs no `age`** | `.github/workflows/backend-tests.yml:18`, whole file | read |
| CI runs `python -m pytest -v` with no `-m` filter | `.github/workflows/backend-tests.yml:61` | read |
| The `pg` marker is declared, and there is no `age` marker | `backend/pytest.ini` | read |
| The frontend does not reference the backup module at all | `frontend/src/**` | grep |

---

## 2. R-12 — remove the password from the process argument vector

### 2.1 The requirement

`pg_dump` and `pg_restore` are given the full connection string, password
included, as a command-line argument:

```python
cmd = [tools.pg_dump, "--format=custom", "--no-owner", "--no-acl",
       "--file", str(output_path), "--dbname", url]      # pipeline.py:109-118
```

On Linux and macOS every local account can read `/proc/<pid>/cmdline`. For the
duration of the dump — minutes on a real database — the database password is
readable by every user on the host. The same applies to `pg_restore`.

This is a **genuine security requirement**: the exposure is real, it is
triggered on every backup and every restore, and it is not documented
anywhere in `docs/BACKUP_OPERATIONS.md`.

It is **not** a command-injection risk. The argument list is passed to
`subprocess.run` without `shell=True`, so the URL is never interpreted by a
shell. That part of the design is correct and must be preserved.

### 2.2 The mechanism, validated empirically

The remediation is to move the password out of the URL and let **libpq** fetch
it from a file. libpq supports two such mechanisms:

1. **`PGPASSFILE`** — a `.pgpass`-format file, path given in the environment.
   The password never appears in the URL, so it never appears in the argument
   vector.
2. **A connection service file** (`PGSERVICEFILE` / `PGSERVICE`) — a per-
   connection file holding `host`, `port`, `dbname`, `user`. The password can
   then come from `PGPASSFILE` or from `PGPASSWORD`.

**This was validated on this host, against the local PostgreSQL 18.4
instance, before the plan was written.** The evidence:

| Test | Command | Result |
|---|---|---|
| **A** — passwordless URL + `PGPASSFILE` | `pg_dump --dbname postgresql://probeuser@127.0.0.1:5432/asala_probe` with `PGPASSFILE` pointing at a `.pgpass` line for that host/port/db/user | libpq printed **`password retrieved from file`** and proceeded to authenticate. The password was taken from the file, not from the URL. |
| **B** — control, no `PGPASSFILE` | the same command without the variable | libpq prompted `Password:` — proving the file, not the URL, was the source in test A. |
| **C** — service file | `pg_dump --dbname service=asala_probe` with `PGSERVICEFILE` pointing at a `[asala_probe]` section | libpq read the section and connected to the host/db/user it named, taking the password from `PGPASSWORD`. |

Test A is the decisive one: **libpq consults `PGPASSFILE` for a URL that
carries no password.** The passwordless URL is a valid, complete connection
specification once the file supplies the secret.

**Windows permission behaviour, also verified on this host.** The `.pgpass`
file created inside the per-user temporary directory inherits this ACL:

```
IdentityReference                      FileSystemRights  AccessControlType
NT AUTHORITY\SYSTEM                   FullControl        Allow
BUILTIN\Administrators                FullControl        Allow
LAPTOP-PAKECT7A\user                  FullControl        Allow
```

Only the current user, SYSTEM and Administrators can read it — there is no
`Everyone` or `BUILTIN\Users` entry. This is exactly the shape
`app.backup.securetemp` already produces, so the same helper enforces it.

> **On Unix, libpq refuses a `.pgpass` file whose mode is not `0600`.** This is
> a hard requirement of the format, not a hardening preference. The file must
> therefore be created with mode `0o600` from the moment it exists — never
> `chmod`ed afterwards. `securetemp.private_file` already does this.

### 2.3 The design

**New module: `backend/app/backup/pgconn.py`.** It owns "how this tool hands a
connection to libpq without putting a secret in the argument vector".

```python
@dataclass(frozen=True)
class ConnectionPlan:
    """How libpq should reach the database, with no secret in the argv."""
    dbname: str          # what goes on the command line, e.g. "host=... dbname=..."
    env: dict[str, str]  # the environment additions: PGPASSFILE / PGSERVICEFILE
    cleanup: Callable[[], None]   # removes the temporary credential file
```

```python
def plan_connection(*, url: str, workdir: Path) -> ConnectionPlan
```

Behaviour:

- Parse the URL with `sqlalchemy.engine.make_url`.
- If the URL carries **no password**, nothing to do: return the URL as the
  `dbname` argument and an empty environment. (This is the common case when
  the operator already uses `PGPASSFILE` or a service file.)
- If the URL **does** carry a password:
  - write a `.pgpass` line
    `host:port:database:username:password` into a private file created by
    `securetemp.private_file(workdir, "pgpass")` (mode `0o600` at creation,
    Windows DACL reduced);
  - build a **passwordless** connection string for the command line;
  - return the environment additions `{"PGPASSFILE": str(path)}`;
  - `cleanup` removes the file.
- The `.pgpass` escape rules must be honoured: `:` and `\` in a field are
  escaped as `\:` and `\\`. A password containing `:` is common enough that
  this must be correct, not best-effort.
- `*` in the password field means "any password" in the `.pgpass` format and
  must be escaped as `\*`, or the entry would match every password for that
  host/port/database/user.

**The pipeline then stops passing the URL.** `pipeline.py` builds the command
as:

```python
cmd = [tools.pg_dump, "--format=custom", "--no-owner", "--no-acl",
       "--file", str(output_path), "--dbname", plan.dbname]
subprocess.run(cmd, capture_output=True, text=True, check=False, env=plan.env)
```

Two details that matter:

- **The `env` must be merged with the inherited environment**, not replace it.
  `pg_dump` needs `PATH`, `SYSTEMROOT` and `TEMP` on Windows. A missing
  `SYSTEMROOT` breaks Windows DLL loading outright.
- **`pg_restore --list` takes no connection argument** (`pipeline.py:668`) and
  therefore needs no change — but it must still run with the same merged
  environment, or it inherits a different `PGPASSFILE` than the restore.

**A new pipeline helper is needed, because the two commands have different
lifetimes.** The backup runs `pg_dump` inside the private work directory; the
restore runs `pg_restore` inside a *different* private work directory. The
`.pgpass` file must live in the same private directory as the operation it
serves, and must be removed when that operation ends.

The cleanest shape is a context manager in `pgconn.py`:

```python
@contextmanager
def connection_arguments(*, url: str, workdir: Path) -> Iterator[ConnectionPlan]:
    """Yield the dbname argument and environment, and remove the credential file."""
```

It creates the `.pgpass` file inside `workdir` (which is already private and
already removed in a `finally`), so **no separate cleanup is needed** — the
existing `remove_quietly(workdir)` in `pipeline.py:274` and `:696` already
removes it. This removes a whole class of "the file survived because the
cleanup was in the wrong place" defect, which is exactly the R-04 lesson.

### 2.4 Files that change

| File | Change |
|---|---|
| `backend/app/backup/pgconn.py` | **New.** `ConnectionPlan`, `plan_connection`, `connection_arguments`, `.pgpass` escaping, passwordless-URL construction. |
| `backend/app/backup/pipeline.py` | `_run_pg_dump` and the `pg_restore` invocation take a `dbname` + `env` instead of the raw URL. `create_backup` and `restore_backup` open the `connection_arguments` context around the command. The `pg_restore --list` call inherits the same environment. |
| `backend/app/backup/tools.py` | Add `merged_environment(*, extra: dict[str, str]) -> dict[str, str]` — a copy of `os.environ` with `extra` applied. Reuses the existing `environment_with_path` idea. |
| `backend/app/config.py` | Optional: `backup_use_passfile: bool = True` — no. **Not needed.** The mechanism is unconditional. |
| `backend/.env.example` | No new variable is required. A comment explaining that the password in `ASALA_BACKUP_DATABASE_URL` is moved into a temporary `PGPASSFILE` and never reaches the command line. |
| `docs/BACKUP_OPERATIONS.md` | New subsection under "Stage 1 — the dump" and "Stage 6 — the restore" describing the `PGPASSFILE` mechanism, and the `.pgpass` escaping rules. |

### 2.5 Test cases

New file `backend/tests/test_backup_pgconn.py` — **no database required**:

| Test | Asserts |
|---|---|
| `test_a_passwordless_url_is_passed_through_unchanged` | No `.pgpass` file is created; the `dbname` is the URL; `env` is empty. |
| `test_the_password_is_not_in_the_command_line_argument` | Given a URL with a password, the `dbname` argument contains **no** password, and the string `supersecret` appears nowhere in `dbname` or in `env`. |
| `test_the_password_is_not_in_the_process_environment` | The password is not in `env` either — only the *path* to the credential file is. |
| `test_the_passfile_holds_the_password` | The `.pgpass` file contains the password, for the right host/port/database/user. |
| `test_the_passfile_is_created_with_owner_only_permissions` | On POSIX: mode is exactly `0o600`. On Windows: no `Everyone`/`BUILTIN\Users` entry, and the owner is granted. **This is the assertion libpq itself enforces**, so it is not optional. |
| `test_a_password_containing_a_colon_is_escaped` | `pa:ss` is written as `pa\:ss`, and libpq would read it back correctly. |
| `test_a_password_containing_a_backslash_is_escaped` | `pa\ss` is written as `pa\\ss`. |
| `test_a_password_containing_an_asterisk_is_escaped` | `pa*ss` is written as `pa\*ss` — otherwise it would match any password. |
| `test_the_passfile_is_removed_when_the_block_ends` | After the context manager exits, the file is gone. |
| `test_the_passfile_is_removed_when_the_caller_raises` | An exception raised inside the block still removes the file. |
| `test_the_passfile_is_removed_when_the_command_fails` | A non-zero exit from `pg_dump` still removes the file. |
| `test_the_merged_environment_keeps_the_inherited_one` | `PATH`, `SYSTEMROOT` and `TEMP` survive; `PGPASSFILE` is added. **Without this the tool breaks on Windows.** |

New cases in `backend/tests/test_backup_pipeline_pg.py` (marked `pg`):

| Test | Asserts |
|---|---|
| `test_the_dump_command_carries_no_password` | Spy on `subprocess.run`; assert the `pg_dump` argv contains no password, and that `PGPASSFILE` is set in the environment passed to it. |
| `test_the_restore_command_carries_no_password` | Same for `pg_restore`. |
| `test_the_backup_still_works_with_a_password_in_the_url` | The end-to-end backup still succeeds with a password-bearing URL — **this is the backward-compatibility proof.** |
| `test_the_restore_still_works_with_a_password_in_the_url` | Same for the restore path. |
| `test_the_passfile_does_not_survive_the_backup` | After `create_backup` returns, no `.pgpass` file remains anywhere under the temp directory. |

### 2.6 Acceptance criteria

- [ ] No password appears in any `pg_dump` or `pg_restore` argument vector.
- [ ] No password appears in the environment handed to either tool.
- [ ] The `.pgpass` file exists only for the duration of one command and is
      removed on every exit path — success, tool failure, and caller exception.
- [ ] On POSIX the `.pgpass` file has mode `0o600` **from creation**. On
      Windows it inherits the private per-user DACL.
- [ ] A backup and a restore both succeed end to end against the disposable
      local database, with a password-bearing URL.
- [ ] The merged environment preserves `PATH`, `SYSTEMROOT` and `TEMP`.
- [ ] `subprocess.run` is still called with an argument list and without
      `shell=True`.
- [ ] No error message, log line or CLI output carries the password.
- [ ] The full backend suite still passes.

### 2.7 Backward-compatibility risks

| Risk | Assessment |
|---|---|
| **libpq refuses a `.pgpass` that is not `0600` on Unix** | **Real, and the main risk.** A `.pgpass` created by `tempfile.mkstemp` is already `0600`, but `securetemp.private_file` must be used rather than `mkstemp` directly so the mode is enforced at creation *and* the Windows DACL is reduced. If the mode is wrong, `pg_dump` fails with a confusing error and the backup is broken. Mitigation: the mode assertion is a **required** test, and the error message when `pg_dump` fails must not swallow the cause entirely. |
| **A password containing `:` or `\`** | **Real.** The `.pgpass` format requires escaping. An unescaped password silently fails to authenticate, or worse, mis-parses. Mitigation: dedicated escaping tests (above). |
| **`*` in the password** | **Real and subtle.** `*` is the wildcard in the password field. Unescaped, the entry matches any password for that host — which still authenticates, so the bug is invisible, but the file no longer pins the password. Mitigation: escaping test. |
| **A URL with no password** | Must keep working unchanged. Mitigation: the pass-through test, and the existing suite. |
| **IPv6 hosts in the `.pgpass` file** | The `.pgpass` host field for IPv6 is the literal address with `:` separators, which collides with the field separator. libpq handles this by allowing `\` escaping in the host field. **This needs an explicit decision** — see Section 8, Open Question 2. |
| **A Unix socket (`host=/var/run/postgresql`)** | The `.pgpass` file is not consulted for socket connections, and a URL with a password and a socket path is unusual. Mitigation: if the URL has no host, skip the passfile and pass the URL through — but then the password stays in the argv, which must be documented rather than silently accepted. See Open Question 3. |
| **Multiple hosts in one URL** | SQLAlchemy's URL is single-host. Not a risk. |
| **The merged environment breaking Windows** | **Real.** Passing a bare `{"PGPASSFILE": ...}` as `env` would drop `SYSTEMROOT` and break DLL loading. Mitigation: the merged-environment test. |
| **`pg_restore --list` running with a different environment** | **Real.** It must see the same `PGPASSFILE`. It does not need a connection today, but a future change might. Mitigation: pass the same merged environment to every `subprocess.run` in the operation. |

### 2.8 Cost / benefit

This is the highest-value item in the plan: it closes a real, always-on
exposure in about one new module and two call-site changes, with no change to
the operator's workflow. The operator's `.env` does not change.

---

## 3. R-14 — explicit PostgreSQL client version/path pinning

### 3.1 The requirement

`find_postgres_tool` selects the **highest** version installed:

```python
newest = max(found, key=version_key)     # tools.py:145
```

Its own docstring claims this means "the tool that matches the server is the
one that is found". **That claim is false.** It selects the newest *client*
installed, which is not necessarily the client that matches the *server*.

On this host only one client is installed (`PostgreSQL\18` → `pg_dump 18.4`),
and the local server is also 18.4 — so the defect is invisible here. On a
machine with PostgreSQL 16 and 18 both installed, and a 16 server, the tool
picks 18.

**This is a reliability item, not a security item.** The consequence is a
version-drift failure at restore time, not data loss. Its severity is
mitigated by R-11, which now refuses an incompatible pair *before*
`pg_restore` runs (`pgversion.check_restore_compatible`, wired into
`pipeline.py:623`). So the outcome is a clear refusal, not a silent
mishandling.

### 3.2 The design

**Pinning by path already exists** — `ASALA_BACKUP_PG_DUMP_BIN` and
`ASALA_BACKUP_PG_RESTORE_BIN` (`config.py:101-102`) accept an absolute path,
and `_resolve` (`tools.py:53-59`) checks it exists and uses it. So the
operator *can* pin today, by full path.

What is missing is **pinning by version**, which is what an operator actually
remembers (`16`, not
`C:\Program Files\PostgreSQL\16\bin\pg_dump.exe`).

**New behaviour for `find_postgres_tool`:**

```python
def find_postgres_tool(name: str, *, version: str | None = None) -> str | None:
    """Find a PostgreSQL client tool, optionally pinned to a version."""
```

- `version=None` (the default, **unchanged behaviour**): newest installed
  wins. This is a deliberate backward-compatibility choice — see Section 3.5.
- `version="16"`: only the `PostgreSQL\16` directory is considered. If that
  version is not installed, the result is `None` — a **refusal**, never a
  silent fallback to a different version. A silent fallback would defeat the
  entire point of pinning.
- On a non-Windows host, `shutil.which(name)` is used, and the version pin
  cannot be honoured by directory discovery. A pinned version on POSIX must
  therefore either (a) be satisfied by the configured path, or (b) be a
  refusal. **Decision needed** — see Open Question 1.

**A new setting: `ASALA_BACKUP_PG_CLIENT_VERSION`**

- `config.py`: `backup_pg_client_version: str = ""  # ASALA_BACKUP_PG_CLIENT_VERSION`
- `.env.example`: documented, empty by default.
- `cli.py::_resolve_tools` passes it to `resolve_tools`.
- `tools.py::resolve_tools` gains a `pg_client_version: str | None = None`
  parameter, forwarded to both `find_postgres_tool` calls.

**The version pin applies to both tools.** A backup taken with `pg_dump` 16
and restored with `pg_restore` 18 would pass the R-11 check (18 ≥ 16) but
still be a surprise. Pinning both to the same version removes that class of
problem entirely.

### 3.3 Files that change

| File | Change |
|---|---|
| `backend/app/backup/tools.py` | `find_postgres_tool(name, *, version=None)`; `resolve_tools(..., pg_client_version=None)`; a `version_key` helper promoted to module level so it can be reused; a `_version_dir_matches` helper. |
| `backend/app/config.py` | Add `backup_pg_client_version: str = ""`. |
| `backend/.env.example` | Document `ASALA_BACKUP_PG_CLIENT_VERSION`. |
| `backend/app/backup/cli.py` | `_resolve_tools` passes `settings.backup_pg_client_version`. |
| `docs/BACKUP_OPERATIONS.md` | Document the setting and the "a pinned version that is not installed is a refusal" rule. |

### 3.4 Test cases

New file `backend/tests/test_backup_tool_pinning.py` — **no database required**:

| Test | Asserts |
|---|---|
| `test_no_pin_keeps_the_newest_version` | Backward compatibility: with several versions present, the newest is still chosen. |
| `test_a_pinned_version_selects_that_version` | With 16 and 18 present, the pin picks 16. |
| `test_a_pinned_version_that_is_not_installed_is_refused` | The result is `None` — **never** a fallback to another version. |
| `test_a_pinned_version_does_not_fall_back_to_path` | With a pin and no matching install, `shutil.which` is not used as a silent fallback. |
| `test_the_version_key_is_numeric` | `18.10` sorts **above** `18.4` — the same numeric rule `pgversion` uses. A textual sort would pick 18.4. |
| `test_a_non_numeric_directory_name_is_handled` | A stray `PostgreSQL\dev` directory does not crash the scan. |
| `test_the_configured_path_still_wins_over_the_pin` | An explicit `ASALA_BACKUP_PG_DUMP_BIN` is used as-is; the pin is a fallback-order change, not an override. **This is the documented precedence and must be explicit.** |
| `test_the_version_pin_is_applied_to_both_tools` | `resolve_tools(pg_client_version="16")` gives both `pg_dump` and `pg_restore` from 16. |

### 3.5 Backward-compatibility risks

| Risk | Assessment |
|---|---|
| **Changing the default would break existing installs** | **Real.** Making the version mandatory, or making "no version found" a refusal, would break every operator who currently relies on discovery. **Mitigation: the default behaviour is unchanged.** Pinning is strictly opt-in. |
| **A pin that resolves to a different path than expected** | **Real.** `ASALA_BACKUP_PG_DUMP_BIN` (a path) and `ASALA_BACKUP_PG_CLIENT_VERSION` (a version) could disagree. **Precedence must be documented and tested:** the explicit path wins; the version pin is used only when no path is configured. |
| **POSIX hosts cannot honour a version pin by discovery** | **Real.** On Linux the client comes from `PATH` or the package manager, and there is no `PostgreSQL\<version>` directory to scan. **Mitigation:** see Open Question 1. A pinned version that cannot be verified must not be silently ignored. |
| **The CI runner has one client version** | **Real.** The CI service is `postgres:16` but the runner's client is whatever the image ships. This is exactly the drift R-11 and R-14 are about — see Section 6.3. |
| **A version directory that is not a version** | Low. Handled by the numeric key and the non-numeric test. |

### 3.6 Acceptance criteria

- [ ] `ASALA_BACKUP_PG_CLIENT_VERSION=16` selects the 16 client on Windows.
- [ ] A pin that is not installed is a **refusal**, never a fallback.
- [ ] With no pin set, the current newest-version behaviour is unchanged and
      every existing test still passes.
- [ ] An explicitly configured path still wins over the pin.
- [ ] The version comparison is numeric, so `18.10` beats `18.4`.
- [ ] The pin applies to both `pg_dump` and `pg_restore`.

---

## 4. R-10 — pooled-host detection: pre-filter, and the real boundary

### 4.1 The honest finding

**The review's framing of R-10 is too strong, and this plan does not repeat
it.** The review said the check "is bypassable by naming". Let us test that
precisely, because the answer is more interesting than the review implied.

The current check:

```python
def _is_pooled_host(host: str) -> bool:
    lowered = host.lower()
    return "-pooler" in lowered or "pooler" in lowered
```

**Measured behaviour** (run against the current `guard.py`, pure string logic,
no connection attempted):

| Host | `_is_pooled_host` | `_is_forbidden_remote` |
|---|---|---|
| `ep-x.aws.neon.tech` | False | **True** — refused |
| `db.example-pooler.com` | **True** — refused | False |
| `pgbouncer.internal` | False | False |
| `pool.prod.internal` | False | False |
| `poo.ler.example.com` | False | False |

So `pgbouncer.internal` and `pool.prod.internal` are indeed **not** caught by
the name check. That part of the review is correct.

**But that is not a bypass**, because the name check is not the control. The
guard has four layers, and the name check is the *first* one:

```
1. no host / no database name      -> refused
2. pooled hostname                 -> refused       <- the name check (R-10)
3. forbidden remote suffix         -> refused       <- .neon.tech, .onrender.com, ...
4. database name on the allow-list -> refused
5. host on the allow-list          -> refused
6. empty allow-list                -> refused
7. verify_connected_database()     -> refused       <- the live identity check
```

**Measured:** a pooler that is *not* named "pooler" **and is explicitly
listed on the allow-list** is admitted by steps 1–6:

```
ALLOWED by name+allowlist: pgbouncer.internal mydb
```

But it is refused unless it is listed:

```
REFUSED by allow-list:   Refused: the target host 'pgbouncer.internal' is not
                         listed in ASALA_BACKUP_ALLOWED_HOSTS. ...
REFUSED by empty allow-list: Refused: ASALA_BACKUP_ALLOWED_DATABASE is not set.
```

**This is the actual finding, and it is the opposite of "bypassable by
naming":**

> The name check adds **nothing** to the protection of a pooled target beyond
> what the allow-list already provides. An operator who allow-lists
> `pgbouncer.internal` has defeated the name check, and the name check could
> be deleted entirely without changing the outcome for that host.

So R-10 is **not a security gap in the current code**. It is a *documentation*
gap: the code's own comments treat the name check as a security control
(`guard.py:27-28`, `:143-146`), and it is not one.

**The one genuine residual risk, stated precisely:**

The name check is the only layer that refuses a pooled target **even when the
operator has deliberately allow-listed it**. For a host on the allow-list, the
pooler check is the *sole* barrier between the operator's intention ("this
local host is safe") and the property that makes a pooled target unusable
("`current_database()` cannot prove which database the session is bound to").

If the name check were removed, a pooled host on the allow-list would rely
entirely on `verify_connected_database` — and that check compares
`current_database()` to the expected name. **On a pooler in transaction-pooling
mode, `current_database()` returns the name of whatever database the pooled
backend happens to be serving**, which may match, or may not. When it does
not match, the check refuses correctly. When it *does* match, the dump is of
the right database by name — but the session was not guaranteed to be bound
to it.

**This is the concrete failure scenario, stated honestly:**

> An operator allow-lists `pgbouncer.internal` because it is the local
> development proxy. The current code refuses it *because of its name*. If the
> name check were removed, or if the proxy were renamed to something without
> the substring `pooler`, the backup would proceed and would depend entirely on
> `current_database()` returning the expected name. On a pooler in
> transaction-pooling mode that name is **not guaranteed** to identify the
> database the dump actually came from.

**This is a real limitation, and it is a limitation of the identity check, not
of the name check.** The name check cannot fix it either — it only happens to
catch two of the possible names.

### 4.2 The fail-closed security boundary, defined

**The actual security boundary is the pair:**

```
  (a) the allow-list           - the operator's explicit, per-host decision
  (b) verify_connected_database - the live proof that the session is bound to
                                  the named database
```

**The boundary rule:** a backup or restore may only proceed when **both** hold:

1. The target host is **explicitly named** in `ASALA_BACKUP_ALLOWED_HOSTS`
   (or `ASALA_BACKUP_RESTORE_ALLOWED_HOSTS`), and the database name is
   explicitly named in the matching allow-list. An empty allow-list refuses
   everything. This is the **operator intent** control.
2. After connecting, the live `current_database()` equals the configured
   database name. This is the **technical** control.

**The pooled-host name check is a third, redundant layer** — a heuristic
convenience that happens to catch a common naming convention. It is *not*
part of the boundary, and the code must stop implying that it is.

**Therefore the remediation is:**

1. **Re-document the boundary** in `guard.py`'s module docstring and in
   `docs/BACKUP_OPERATIONS.md`. The docstring currently lists the pooled-host
   rule as if it were a primary control (line 27-28). It must say plainly
   that it is a **pre-filter on a name**, that it is **defence in depth**, and
   that the authoritative checks are the allow-list and the connected identity
   verification.
2. **Rename the function** from `_is_pooled_host` to
   `_looks_like_a_pooled_host_name`, so the name says what it does and nobody
   later "simplifies" it into a real control or removes it believing it is
   load-bearing.
3. **Keep the check, and keep it refusing.** It is a cheap, decisive early
   refusal for the most common naming convention, and it stops an operator
   from casually pointing the tool at a production pooler. Removing it would
   be a **regression** in convenience and in the "refuse the obvious mistake
   early" property that the guard's ordering is built around.
4. **Do not attempt a technical pooled-connection detection.** There is no
   reliable, portable way for a client to ask libpq "am I behind a pooler?"
   — PgBouncer does not advertise itself, and `SHOW POOLS` requires pooler
   credentials. Attempting it would create a false sense of assurance.
5. **Add the limitation to the residual-risk register**, so a future reader
   knows exactly what the boundary does and does not cover.

**What is NOT claimed:** R-10 is not exploitable today. It requires an
operator to explicitly allow-list a pooled host that they believe to be a
local development proxy. That is a configuration mistake, caught by a
defence-in-depth layer, in a tool whose whole design is "the operator must
explicitly authorise every host."

### 4.3 Files that change

| File | Change |
|---|---|
| `backend/app/backup/guard.py` | Rename `_is_pooled_host` → `_looks_like_a_pooled_host_name`; rewrite the module docstring to state the real boundary; add a comment at the call site explaining that the allow-list and the identity check are the controls. **No behaviour change.** |
| `docs/BACKUP_OPERATIONS.md` | New subsection: "The backup target boundary" — the two authoritative controls, the pre-filter's real role, and the stated limitation. |
| `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md` | Add a short "Resolution" note under R-10 recording the refined finding and pointing at this plan, so a later reader of the review does not take the original wording as the final position. |

### 4.4 Test cases

New file `backend/tests/test_backup_pooler_prefilter.py` — **no database
required**:

| Test | Asserts |
|---|---|
| `test_a_pooled_host_name_is_refused_early` | `db.example-pooler.com` is refused, and the refusal happens **before** any connection — proven by a spy on `create_engine`. |
| `test_a_neon_shaped_host_is_refused` | `.neon.tech` and `.onrender.com` are refused. |
| `test_the_prefilter_is_not_the_boundary` | **The central test.** A host *not* named "pooler" and *not* remote is **admitted** by the string checks when it is on the allow-list — proving the name check is not the control and that the allow-list is. |
| `test_the_allow_list_refuses_an_unlisted_host` | A host that is not on the allow-list is refused, whatever it is called. |
| `test_an_empty_allow_list_refuses_everything` | Both allow-lists empty → refused. |
| `test_the_database_name_must_be_listed` | A listed host with an unlisted database is refused. |
| `test_the_refusal_message_names_the_prefilter_as_a_name_check` | The refusal message says the host **looks like** a pooled host, so the wording matches the real guarantee. |

### 4.5 Acceptance criteria

- [ ] The guard's docstring names the allow-list and `verify_connected_database`
      as the authoritative controls, and the pooled-host check as a
      defence-in-depth pre-filter.
- [ ] The function name no longer implies a security guarantee.
- [ ] **No behavioural change**: the same hosts are refused as before, and
      the existing guard tests all still pass unchanged.
- [ ] `docs/BACKUP_OPERATIONS.md` states the boundary and the limitation.
- [ ] The residual risk is written down in the review document.

### 4.6 Backward-compatibility risks

| Risk | Assessment |
|---|---|
| **Renaming a private function** | None — `_is_pooled_host` is module-private. It must be checked with a grep before the rename; `migrations/guard.py` is out of scope and must not be touched. |
| **Rewording the refusal message** | **Real, minor.** The message is asserted in tests. The wording change is a test update, and the CLI redacts the message before printing, so no operator-visible contract breaks beyond the wording. |
| **A reader takes the rename as "the check was removed"** | Mitigated by the docstring and by Section 9 of this plan. |

---

## 5. CI — make the age-dependent tests actually run, and get a POSIX permission run

### 5.1 The gap, verified

`.github/workflows/backend-tests.yml` runs on `ubuntu-latest` with a
`postgres:16` service and executes `python -m pytest -v`. Two problems:

**Problem A — `age` is never installed.** A grep across all four workflow
files finds no `age` installation step. Every age-dependent test therefore
**skips silently** in CI. The affected tests are:

- `backend/tests/test_backup_secure_temp.py::test_the_encrypt_and_decrypt_round_trip_still_works`
- `backend/tests/test_backup_secure_temp.py::test_a_plugin_identity_is_used_unchanged`
- `backend/tests/test_backup_secure_temp.py::test_a_native_pq_identity_is_converted_into_a_private_location`
- `backend/tests/test_backup_secure_temp.py::test_the_converted_identity_is_removed_after_a_successful_conversion`
- `backend/tests/test_backup_secure_temp.py::test_the_converted_identity_is_removed_when_the_caller_raises`
- `backend/tests/test_backup_secure_temp.py::test_a_failed_conversion_leaves_nothing_behind`
- `backend/tests/test_backup_secure_temp.py::test_a_conversion_that_writes_nothing_is_refused`
- `backend/tests/test_backup_secure_temp.py::test_an_unrecognised_identity_is_refused_and_creates_nothing`
- `backend/tests/test_backup_secure_temp.py::test_the_private_key_is_never_written_to_a_shared_location`
- `backend/tests/test_backup_secure_temp.py::test_the_backup_and_restore_round_trip_still_works` (`pg`)
- `backend/tests/test_backup_pipeline_pg.py` (the whole end-to-end file)
- `backend/tests/test_backup_cli_pg.py` (the whole file)
- `backend/tests/test_backup_secure_temp.py::test_the_backup_work_directory_is_private` (`pg`)
- `backend/tests/test_backup_pg_version_and_names.py::test_an_incompatible_version_blocks_the_restore_before_pg_restore_runs` (`pg`)
- `backend/tests/test_backup_artifact_integrity.py` (the age-dependent parts of
  the file)
- `backend/tests/test_backup_pipeline_pg.py` (the whole end-to-end file)

Verified skip sites, by file:

| File | Age-related skip sites |
|---|---|
| `test_backup_secure_temp.py` | `_age_executable()` — one helper, used by every age test in the file |
| `test_backup_cli_pg.py` | `_find_age()` (line 48) and the `age_executable` fixture |
| `test_backup_pipeline_pg.py` | `_age_executable()` (line 74) and the `ExecutableMissing` handler (line 88) |
| `test_backup_artifact_integrity.py` | `the age CLI was not found` (line 588), `age-keygen is not available.` (line 609), `the age keygen output format was not understood.` (line 616) |
| `test_backup_pg_version_and_names.py` | `the age CLI was not found` (line 627) and the `age-keygen` skips (lines 648, 655) |

**So the skip is not one helper in one file — it is at least five helpers
across five files.** Every one of them must be changed for the CI guarantee to
hold. This is the concrete shape of the CI gap.

**This is a genuine security-verification gap.** The encryption round-trip,
the identity-cleanup guarantees and the whole pipeline are *never executed* in
CI. A regression that broke `age` handling, or that stopped the plaintext
dump from being deleted, would merge green.

**Problem B — the POSIX permission assertions never run.** The security
guarantee in `securetemp.py` is "the mode is applied **at creation**, not
afterwards" (`securetemp.py:135`, `:167`) and "the directory is `0o700`". The
tests that prove this are `@pytest.mark.skipif(not POSIX, ...)`:

- `test_the_unix_mode_is_applied_at_creation_not_after`
- `test_restrict_unix_defeats_a_permissive_umask`

and the mode assertions inside `test_a_private_directory_is_not_world_readable`
and `test_a_private_file_is_not_world_readable` take the `POSIX` branch only on
a POSIX host.

CI already runs on `ubuntu-latest`, so these **would** run there — but the
review could not confirm they passed, because they were never executed in a
recorded run, and the R-02/R-03/R-15 guarantees rest entirely on them.

**Problem C — the client/server version drift is visible in the workflow
itself.** The service is `postgres:16` while the runner's client tools come
from the runner image. That is precisely the R-14 drift. R-11 now refuses an
incompatible pair, so this surfaces as a clear refusal rather than a silent
mishandling — but it means the CI backup tests may fail for a reason that has
nothing to do with the code under test.

### 5.2 The design

**A. Install `age` in CI, and make its absence a failure rather than a skip.**

- Add a step that installs `age`. On `ubuntu-latest` the simplest reliable
  route is the `FiloSottile/age` GitHub Action, or a direct download of the
  release archive with a checksum.
- Add a **verification step** after the install that runs `age --version` and
  fails the job if `age` is missing. A tool that is silently absent is the
  whole problem.
- Add a **`required` marker** so that an age-dependent test cannot skip
  silently. Two options:
  - **Preferred:** set the environment variable `ASALA_BACKUP_REQUIRE_AGE=1`
    in the CI workflow, and change the age-dependent tests to **fail** rather
    than skip when that variable is set. This keeps the local developer
    experience unchanged (skip when `age` is genuinely absent) while making
    CI strict.
  - **Alternative:** add an `age` marker in `pytest.ini` and run CI with
    `-m "not age"` excluded / `-m age` required. This requires every age test
    to be marked, and a test that forgets the marker still skips silently.
    **The environment-variable approach is preferred**, because the failure
  mode is "the variable is set and the tool is missing" — which is a
  precondition the test can check directly, with no marker bookkeeping.

**B. Fail if any test skipped for a required reason.**

A blanket `-p no:cacheprovider` is not needed. The cleanest mechanism is a
`conftest.py` hook that, when `ASALA_BACKUP_REQUIRE_AGE=1` is set, turns an
`age`-related skip into a **failure**:

```python
# backend/tests/conftest.py
def pytest_runtest_makereport(item, call):  # hookwrapper
    ...
```

Simpler and more robust: in the `age` fixture/helper that currently calls
`pytest.skip("the age CLI was not found")`, check the environment variable
first and raise `pytest.fail(...)` instead. This is a two-line change in each
of the two helper functions (`_age_executable` in
`test_backup_secure_temp.py`, `_find_age` in `test_backup_cli_pg.py`) plus the
`age_executable` fixture.

**C. A dedicated POSIX permission job.**

Add a second job to `backend-tests.yml` (or a separate workflow) that:

- runs on `ubuntu-latest`;
- **does not need PostgreSQL** — the POSIX permission assertions are
  database-free;
- runs `pytest tests/test_backup_secure_temp.py -v -k "unix_mode or restrict_unix or private_directory or private_file"` with
  `ASALA_BACKUP_REQUIRE_AGE=1`;
- **fails on any skip.**

Splitting it out has a specific benefit: the POSIX permission assertions are
the only ones that can actually prove the `0o700`/`0o600` guarantee, and they
need **no database**, so they can run fast, in parallel with the main job, and
cannot be masked by a database failure.

**D. Pin the PostgreSQL client version in CI.**

The `postgres:16` service and the runner's client tools should agree. The
runner image ships a specific client version; the workflow should state which
one it expects, or install the matching client. Simplest and most honest:
add a step that prints `pg_dump --version` and `pg_restore --version`, so the
run log records the client version — and, once R-14 lands, pin it with
`ASALA_BACKUP_PG_CLIENT_VERSION`.

**E. Add a "no test silently skipped" assertion for the backup suites.**

The backup tests are the ones that matter most here, and they are the ones
that skip most. A dedicated CI step that runs the backup suites and asserts a
minimum number of passed tests would catch a regression that turns the suite
into skips.

```yaml
- name: Run the backup suites
  run: python -m pytest tests/test_backup_*.py -v -p no:randomly
```

followed by a check that the pass count is above a floor. Concretely: parse
the pytest summary and fail if `passed` is below the expected count, or if
`skipped` exceeds a small threshold. This is the difference between "the
suite passed" and "the suite ran".

### 5.3 Files that change

| File | Change |
|---|---|
| `.github/workflows/backend-tests.yml` | Install `age`; verify it; set `ASALA_BACKUP_REQUIRE_AGE=1`; add the POSIX-permission job; print the client versions; add the backup-suite pass-count check. |
| `backend/pytest.ini` | Declare the new `age` marker if the marker approach is used for any test. |
| `backend/tests/conftest.py` | **New.** The shared "a required tool is missing → fail, do not skip" behaviour. |
| `backend/tests/test_backup_secure_temp.py` | `_age_executable()` fails instead of skipping when the variable is set. |
| `backend/tests/test_backup_cli_pg.py` | `_find_age()` (line 48) and the `age_executable` fixture: same change. |
| `backend/tests/test_backup_pipeline_pg.py` | `_age_executable()` (line 74) and the `ExecutableMissing` handler (line 88): same change. |
| `backend/tests/test_backup_artifact_integrity.py` | The `age CLI was not found` (line 588) and `age-keygen` skips (lines 609, 616): same change. |
| `backend/tests/test_backup_pg_version_and_names.py` | The `age CLI was not found` (line 627) and `age-keygen` skips (lines 648, 655): same change. |
| `docs/BACKUP_OPERATIONS.md` | Note that CI installs `age` and runs the POSIX permission assertions, so the guarantee is verified on every PR. |

### 5.4 Acceptance criteria

- [ ] `age --version` succeeds in CI, verified by a step that fails if it does
      not.
- [ ] The age-dependent backup tests **run** in CI — not skip. The CI log
      shows them as `PASSED`.
- [ ] The POSIX permission assertions
      (`test_the_unix_mode_is_applied_at_creation_not_after`,
      `test_restrict_unix_defeats_a_permissive_umask`) execute on the Linux
      runner and pass.
- [ ] The Linux job fails if any backup test skips for a missing-tool reason.
- [ ] The Linux job fails if the backup suite's pass count falls below the
      expected floor.
- [ ] The `pg_dump --version` output appears in the CI log.
- [ ] The workflow still passes on `push` and `pull_request`.
- [ ] A deliberate regression (for example, changing `FILE_MODE` to `0o644`)
      makes the Linux job **fail**. **This must be verified by temporarily
      applying the regression locally, then reverting it.**

### 5.5 Backward-compatibility risks

| Risk | Assessment |
|---|---|
| **The CI image does not have a matching `age` release** | **Real.** The `age` release must be pinned to a version and the download checksum verified. Mitigation: pin the version and the checksum. |
| **Making the tests fail instead of skip breaks a developer without `age`** | **Real.** Mitigation: the behaviour is gated on `ASALA_BACKUP_REQUIRE_AGE=1`, which only CI sets. A developer with `age` installed is unaffected. |
| **`conftest.py` is new and could collide with an existing one** | Low — there is no `conftest.py` in `backend/tests` today (verified). |
| **The extra job increases CI minutes** | Low and acceptable: the POSIX job needs no database and runs in parallel. |
| **The pass-count floor becomes brittle** | **Real.** Every added test raises the count, and a removed test lowers it. Mitigation: set the floor with a small margin below the current count and update it deliberately. |
| **The CI client version drifts from the `postgres:16` service** | **Real and pre-existing.** Once R-14 lands, pin it. Until then, print it so the drift is visible in the log. |

---

## 6. What is genuinely required versus optional

### 6.1 Genuine security requirements

| # | Requirement | Why it is genuine |
|---|---|---|
| **S1** | The database password must not appear in the `pg_dump` / `pg_restore` argument vector. | A real, always-on exposure: any local account can read `/proc/<pid>/cmdline` for the duration of every backup and every restore. The fix is validated (Section 2.2). |
| **S2** | The age-dependent backup tests must **run** in CI, not skip. | The encryption round-trip, the identity-cleanup guarantee and the whole pipeline are currently never executed in CI. A regression that stopped the plaintext dump from being deleted would merge green. |
| **S3** | The POSIX permission assertions must be executed on a Linux runner. | The `0o700`/`0o600` guarantee — the whole of R-02, R-03 and R-15 — rests on assertions that are skipped on Windows and have no recorded Linux execution. |

### 6.2 Reliability and documentation items

| # | Item | Why it is not a security requirement |
|---|---|---|
| **N1** | R-14 — client version pinning. | The consequence is a version-drift failure at restore time. R-11 already refuses an incompatible pair before `pg_restore` runs, so the outcome is a clear refusal, not a silent mishandling. |
| **N2** | R-10 — re-document the pooled-host check as a pre-filter. | Measured: the name check adds nothing beyond the allow-list. A pooled target not on the allow-list is refused; one that **is** on the allow-list was a deliberate operator decision. See Section 4.1 for the honest statement, including the one real residual limitation. |

### 6.3 Recommended, but not required

| # | Item | Note |
|---|---|---|
| **O1** | Pin the PostgreSQL client version in CI to match the `postgres:16` service. | The drift is visible in the workflow. Cheap to fix once R-14 lands. |
| **O2** | Print `pg_dump --version` / `pg_restore --version` in the CI log. | Makes the drift visible even before R-14. |
| **O3** | Add a `require-tools` conftest hook for `pg_dump`/`pg_restore`, not just `age`. | The same silent-skip problem applies to the PostgreSQL client tools. |

---

## 7. Implementation order and dependencies

```
  [1] R-12  (new module pgconn.py + pipeline changes)
        |  independent
        v
  [2] R-14  (tools.py version pinning + config)
        |  independent; optionally pins CI's client
        v
  [3] CI    (install age, POSIX job, strict skips)
        |  runs the tests that [1] and [2] add
        v
  [4] R-10  (documentation + rename; no behaviour change)
        can be done at any point
```

**Suggested order: R-12 → R-14 → CI → R-10.**

- R-12 first, because it is the only genuine security requirement in the code
  change set, and because its new tests need the CI work to be enforced.
- R-14 second, because it changes `tools.py`, which R-12 also touches
  (`merged_environment`), so doing them together keeps the diff small.
- CI third, because it is what makes the new tests meaningful — a test that
  never runs proves nothing. **Do the CI work before adding the R-12 tests,
  so the tests are exercised from their first commit.**
- R-10 last, because it is documentation and a rename with no behavioural
  change, and it should describe the state of the code after R-12 and R-14.

---

## 8. Open questions — decisions needed before implementation

These are the points where a decision changes the implementation. Each has a
recommended answer.

### Open Question 1 — POSIX hosts and a pinned client version

On Windows the client lives in `PostgreSQL\<version>\bin`, so a version pin
is discoverable. On Linux the client comes from `PATH` or the package manager,
and there is no version directory to scan.

**Recommendation:** on POSIX, a pinned version is honoured **only** if the
resolved client reports that version (`pg_dump --version` is already parsed
by `pgversion.tool_version`). If the version does not match, the pin is a
**refusal**, not a warning. This makes the pin mean the same thing on both
platforms and avoids a silent no-op. The cost is that a POSIX operator who
pins `16` must have exactly that client installed — which is the point.

### Open Question 2 — IPv6 hosts in the `.pgpass` file

The `.pgpass` format is colon-separated, and an IPv6 literal contains colons.
libpq's documented behaviour is that the host field may use backslash
escaping for exactly this case.

**Recommendation:** escape the host field with the same backslash rules as the
password field. Add a test for an IPv6 loopback (`::1`) target. If the
escaping proves unreliable across libpq versions, the fallback is to use a
**service file** for IPv6 targets instead — the service format is
line-based and has no separator problem.

### Open Question 3 — a Unix-socket target

A URL with `host=/var/run/postgresql` has no host in the `.pgpass` sense, so
libpq does not consult the file, and the password would stay in the argv.

**Recommendation:** if the target has no network host, **refuse** the backup
rather than pass a secret in the argv. A Unix-socket target is a local
development convenience, and the tool's own allow-list requires an explicit
host name — so a socket target is almost certainly a misconfiguration. This
needs a decision because it changes behaviour for anyone currently backing up
over a socket.

### Open Question 4 — the CI pass-count floor

**Recommendation:** set the floor at the current count minus a small margin,
and raise it deliberately whenever a test is added. Record the number in the
workflow file as a comment next to the check, so the next person knows where
it came from.

### Open Question 5 — the `ASALA_BACKUP_REQUIRE_AGE` name

**Recommendation:** use a single generic variable — `ASALA_BACKUP_REQUIRE_TOOLS=1` —
so the same mechanism extends to `pg_dump`/`pg_restore` (Open Question O3)
without adding a second variable. The `conftest.py` hook reads it once.

---

## 9. Final assessment — what this plan does and does not claim

**R-12 is a real, currently-open exposure.** The database password is in the
`pg_dump` and `pg_restore` argument vector on every run. The fix is
mechanism-level (libpq's own `PGPASSFILE`), validated empirically on this
host, and does not change the operator's workflow.

**R-14 is a reliability item.** The newest-client selection is wrong, but
R-11 already converts the consequence into a clear refusal.

**R-10 is not exploitable today, and the review's framing overstated it.**
The measured behaviour is:

- a pooled host that is **not** on the allow-list is refused;
- a pooled host that **is** on the allow-list is admitted by the string
  checks — and would be admitted even if the name check were deleted.

So the name check is **not** the control, and no concrete bypass of the
current code exists. The one real limitation is that, for an allow-listed
pooled host, `current_database()` is the only remaining guarantee, and on a
transaction-pooling proxy that name is not guaranteed to identify the
database the dump actually came from. The remediation is therefore
**documentation and naming** — to stop the code implying a guarantee it does
not provide — plus keeping the pre-filter as the cheap early refusal it
actually is. **No behaviour change is proposed.**

**The CI work is what makes the rest verifiable.** At present the age
pipeline and the POSIX permission guarantees are unverified by any automated
run. That is the finding with the widest blast radius: not a bug, but the
absence of the evidence that would have caught one.

### Residual risk after this plan

| Residual | Severity | Mitigation |
|---|---|---|
| A pooled target on the allow-list relies on `current_database()` alone | Low | Documented (Section 4.2); the operator's allow-list decision is the primary control. A technical pooler-detection mechanism does not exist in libpq. |
| A Unix-socket target may keep the password in the argv | Low | Open Question 3; the recommendation is to refuse. |
| The `.pgpass` format's escaping rules are subtle | Low | Dedicated escaping tests; the "wildcard password" case is explicitly covered. |
| CI client/server version drift | Low | Print the client version; pin it once R-14 lands. |
| The CI pass-count floor is brittle | Informational | Deliberate maintenance; documented in the workflow file. |

---

## 10. Boundaries observed while producing this plan

- **No file was modified.** The only file written is this document.
- **No database was connected to except the local PostgreSQL 18.4 instance**
  on `127.0.0.1`, and only to characterise libpq's own authentication
  behaviour for Section 2.2. Three probes were used, each with a synthetic
  user name; the probe files were deleted afterwards.
- **No remote, Neon, pooled or production database was contacted.** The
  remote host in `backend/.env` was never used.
- **No migration was run.** No key was generated. No credential value appears
  in this document.
- **No deployment, commit, push, merge or PR.**
- `backend/migrations/guard.py` was not modified and is not in scope.
