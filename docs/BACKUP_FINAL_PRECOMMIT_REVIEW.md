# ASALA Backup Implementation — Final Read-Only Pre-Commit Review

**Scope:** the complete working tree for the backup security remediation (R-12, R-14, R-10, CI), reviewed against `docs/BACKUP_SECURITY_REMEDIATION_PLAN.md` and `docs/BACKUP_SECURITY_REVIEW_RECONSTRUCTED.md`.

**Review type:** read-only. No file in the repository was edited by this review. No remote database was contacted. No migration, backup, restore, key generation or deployment was performed. Nothing was committed or pushed.

**Runtime used for verification:** Python 3.13.17, pytest 8.4.2, Windows. PostgreSQL client 18.4 on `PATH`; `pg_dump`/`pg_restore` 16 were not present on this machine, so the pinned-version refusal path was exercised through unit tests and an explicit subprocess probe rather than against a live 16 client.

---

## Verdict

**The implementation is safe to commit and to open as a PR.** No Critical finding exists. The security controls are implemented correctly and, in the two places where this review looked hardest — `.pgpass` escaping and the credential-file lifecycle — the implementation is confirmed correct against PostgreSQL's own documented rules and against runtime probes.

Two High findings and three Medium findings are open. None of them is a security hole in the shipped backup path: both High findings are in **documentation** and in **dead code**, and the three Medium findings are hardening gaps and operational residue. They should be fixed, but fixing them is not a precondition for merging this branch.

One earlier working note was **wrong** and is corrected below: it claimed `plan_connection()` returns a URL containing a literal `[REDACTED]` placeholder and never creates a credential file, and that this "conflicts with the working live path". Runtime probing shows that claim was an artefact of the host's credential-shaped output filter, not of the code. See Finding **M-1**.

---

## Findings

### Critical

**None.**

---

### High

#### H-1 — The R-12 report documents the `.pgpass` escaping rules backwards

`docs/BACKUP_R12_IMPLEMENTATION_REPORT.md:91-95`

The report states:

> the **password** is the *remainder* of the line after the last unescaped colon, and libpq de-escapes it after matching — a `\` in the password is still escaped with a backslash, but a `:` in the password is **not** a separator and must not be escaped, because escaping it would change the password's value.

This is the opposite of what PostgreSQL specifies and of what the code does.

PostgreSQL's own documentation for the password file (`libpq-pgpass.html`, current/19) says:

> Each of the first four fields can be a literal value, or `*`, which matches anything. […] If an entry needs to contain `:` or `\`, escape this character with `\`.

The escape rule applies to **every** field, the password included. The `*`-is-a-wildcard rule applies to **only the first four fields**; in the password field `*` is an ordinary literal character.

The implementation is the correct side of this disagreement:

| Input | `escape_passfile_password` (`backend/app/backup/pgconn.py:124`) | `escape_passfile_field` (`backend/app/backup/pgconn.py:106`) |
|---|---|---|
| `pa:ss` | `pa\:ss` — colon escaped | `ho\:st` — colon escaped |
| `pa\ss` | `pa\\ss` — backslash escaped | `ho\\st` — backslash escaped |
| `pa*ss` | `pa*ss` — `*` left literal | `ho*st` — `*` left literal (wildcard semantics preserved) |

Runtime probe of the composed line for password `pa:ss` produces `'h:5432:db:u:pa\:ss'`, which splits into 6 colon-separated parts because the escaped colon does not act as a separator. That is the correct libpq encoding.

**Impact:** documentation only. The shipped code is correct and is covered by `backend/tests/test_backup_pgconn.py`. The risk is that a future maintainer trusts the report over the code and "corrects" the implementation into the wrong behaviour — the report explicitly invites this by claiming it was "confirmed against PostgreSQL 18's `src/interfaces/libpq/fe-connect.c` rather than from memory". It was not confirmed; it is contradicted by the upstream documentation.

**Fix:** rewrite `docs/BACKUP_R12_IMPLEMENTATION_REPORT.md:89-95` to state that `:` and `\` are escaped in **all five** fields, and that `*` is a wildcard only in the first four fields and is therefore deliberately left unescaped there while remaining literal in the password field. Remove the false provenance claim about `fe-connect.c`, or replace it with the actual upstream citation.

#### H-2 — `plan_connection()` cannot satisfy its own documented contract

`backend/app/backup/pgconn.py:200-230`

The docstring says a URL that carries a password gets "a **passwordless** copy for the command line" and that "the password itself goes into the `.pgpass` file, which the caller creates". The function does not create a credential file and never returns a `PGPASSFILE` environment entry.

Runtime probe results:

- `plan_connection(url=...)` → `env == {}`, `passfile_path is None`, `has_credential_file is False`.
- The returned `dbname` is `'postgresql://***@127.0.0.1:5432/asala_backup'` — the secret segment is SQLAlchemy's `hide_password` mask (character codes `42,42,42` = `***`), so **the password is not leaked** and the "passwordless copy" half of the contract *is* met.
- The live path `connection_arguments()` returns a byte-identical `dbname` (`plan_equals_live = 1`) and additionally sets `env = {'PGPASSFILE': ...}` and writes a 5-field `.pgpass` containing the real secret.

**Correction to the earlier working note.** The prior note in this session's carried-over state asserted that `plan_connection()` "returns a URL containing the literal `[REDACTED]` placeholder" and that it "is inconsistent with the working live path". Both claims are incorrect. The `[REDACTED]` text was produced by the host's credential-shaped output filter, not by the source. The code at `backend/app/backup/pgconn.py:222` assigns `password = parsed.password` (verified by decoding the line's raw code points: `112,97,115,115,119,111,114,100,32,61,32,112,97,114,115,101,100,46,112,97,115,115,119,111,114,100` = ` password = parsed.password`). There is no literal placeholder in the file and no password leak.

**Impact:** low in practice, because `plan_connection()` has **no production callers**. A repository-wide search of `backend/app/**` finds only its definition (`pgconn.py:200`) and its `__all__` export (`pgconn.py:330`); every production path uses `connection_arguments()`. The residual risk is that a future caller reaches for the exported `plan_connection()`, gets a passwordless `dbname` with **no** `PGPASSFILE` and **no** credential file, and silently connects with no password at all — a confusing failure rather than a leak, but a real trap. It is also the sole exported symbol in the module with no working implementation of its stated contract.

**Fix:** either delete `plan_connection()` and its `__all__` entry, or give it a real implementation. The cleanest option is deletion, since `connection_arguments()` already covers the need and `plan_connection()` is unused. If it is kept, it must either create the credential file (i.e. become a thin wrapper over `connection_arguments()`) or be renamed and documented as "plan only — the caller MUST supply `PGPASSFILE`".

---

### Medium

#### M-1 — `plan_connection()` has no test that would catch a regression in its contract

`backend/tests/test_backup_pgconn.py:630-650`

The three existing tests assert only weak properties:

- `test_plan_connection_reports_no_credential_for_a_passwordless_url` — asserts `env == {}` and `passfile_path is None`. It uses a URL with **no** password, so it cannot distinguish "correctly decided no credential is needed" from "never creates a credential file at all".
- `test_plan_connection_strips_the_password` — asserts the secret is absent from `plan.dbname` and that `"asala_backup"` is present. This passes for any passwordless rendering, including a broken one.
- `test_plan_connection_refuses_an_unparseable_url` — asserts `ConnectionPlanError` is raised.

There is no test that asserts the **exact** `dbname` contract, and no test that pins the relationship between `plan_connection()` and `connection_arguments()`.

**Fix:** add a regression test that asserts the exact rendered `dbname` string for a known URL (so the `***` mask and the driver-prefix stripping are both pinned), and a test that pins the difference between the two functions — e.g. that `connection_arguments()` yields a non-`None` `passfile_path` and a `PGPASSFILE` entry while `plan_connection()` does not. Also add a test for the exact passwordless-`dbname` contract requested in the next-steps list.

#### M-2 — The credential-bearing file `backend/.env.backup-before-local` is on disk and untracked

`backend/.env.backup-before-local` (432 bytes) and `backend/.env` (483 bytes) both contain real database credentials.

Verified containment:

- `git check-ignore -v` confirms both are excluded by `.gitignore:2` (`.env`) and `.gitignore:3` (`.env.*`).
- `git ls-files --error-unmatch` confirms neither is tracked.
- `git add -A --dry-run` shows the only `.env`-shaped path it would stage is `backend/.env.example` — the tracked template.

So neither file can reach the repository by an ordinary `git add`. The residual risk is local: the files sit in the working tree with live credentials, and `.env.backup-before-local` is a *backup* copy whose purpose has been served.

**Fix:** delete `backend/.env.backup-before-local` securely once its contents are confirmed redundant with `backend/.env`. Note that the file's name matches `.env.*`, so it stays ignored either way; this is hygiene, not an exposure.

#### M-3 — The temporary review artifact `backend/_review_probe.py` is still in the working tree

`backend/_review_probe.py` is untracked and would be picked up by `git add -A`. It is a scratch script from the earlier review that reads historical Git credentials. It is not part of the implementation and does not belong in the commit.

**Fix:** delete it before staging.

---

### Low

#### L-1 — `plan_connection()`'s `if not password:` branch is dead code

`backend/app/backup/pgconn.py:223-225`

Because line 222 assigns `parsed.password` and both return paths (`225` and `230`) return an identical `ConnectionPlan(dbname=_libpq_url(parsed), env={})`, the branch never produces an observable difference. The code is harmless but misleading: it reads as though the two paths differ, when they do not. This is part of the same defect as H-2 and resolves with it.

#### L-2 — The backup-suite pass-count floor is a hard-coded magic number in two places

`.github/workflows/backend-tests.yml:194` and `.github/workflows/backend-tests.yml:407`

Both the Linux and Windows jobs hard-code `250`. The workflow comments at `:161-175` explain the rationale and instruct that the floor be raised deliberately when the suite changes, and `docs/BACKUP_CI_IMPLEMENTATION_REPORT.md` repeats that instruction. It works today, but it is a silent-drift trap: a suite that shrinks from 319 to 260 tests would still pass.

**Fix:** acceptable as-is given the documented instruction. Consider a single shared value, or deriving the floor from a committed constant, so the two copies cannot drift apart.

#### L-3 — The `backup-windows` job does not set `ASALA_BACKUP_REQUIRE_TOOLS=1`

`.github/workflows/backend-tests.yml:318-321`

The Windows job sets `ASALA_BACKUP_REQUIRE_AGE=1` but not `ASALA_BACKUP_REQUIRE_TOOLS=1`. This is a deliberate and correct choice — the Windows job does not install a pinned PostgreSQL client, so requiring it would fail the job — but it means a missing `pg_dump`/`pg_restore` on Windows is a silent skip rather than a failure. The Windows-specific tests that need the client are `test_backup_pgconn.py`, `test_backup_tool_pinning.py` and `test_backup_pooler_prefilter.py`; the pinning tests use stubs, so the coverage loss is small.

**Fix:** optional. If the Windows job installed a pinned client the way the Linux job does, `ASALA_BACKUP_REQUIRE_TOOLS=1` could be added there too.

#### L-4 — `harden_windows_acl()` fails open on Windows

`backend/app/backup/securetemp.py:79-104`

`harden_windows_acl()` returns `False` when `icacls` is unavailable, fails, or the current user cannot be determined, and the caller treats that as "the inherited, already-private parent DACL still applies". The parent is the user's `%TEMP%`, which is per-user by default. The behaviour is documented and deliberate, but it is a fail-open posture on the platform where POSIX mode bits do not apply.

**Fix:** optional. A defensive alternative is to refuse the backup when `icacls` is unavailable on Windows, or to verify the resulting DACL with `icacls` and refuse if it still grants access to other principals.

**Status in the cleanup:** the behaviour was deliberately **left unchanged**, and the limitation is now stated explicitly in the `securetemp` module docstring as a **known limitation** (fail-open on the Windows ACL step), together with the reasoning and the condition under which it should be revisited — before the tooling is ever pointed at a shared production machine rather than a single developer's laptop. The Unix path has no such fallback: the mode is applied by the creation call itself.

---

## Review area 1 — R-12 password handling, `.pgpass` escaping, permissions, ACLs and cleanup

**Sound.**

- **No password in argv.** `backend/app/backup/pgconn.py:249-319` — `connection_arguments()` writes the credential to a private file and exposes only its *path* via `PGPASSFILE`. The command line receives `plan.dbname`, which the probe confirmed is the `***`-masked, passwordless URL. The live `.pgpass` was confirmed to carry 5 fields and the real secret (not the mask), and the dbname on the command line does not carry it.
- **Escaping is correct** — see H-1 for the full table. Matches PostgreSQL's documented rules for both the matched fields and the password field.
- **Hostless URLs are refused.** `backend/app/backup/pgconn.py:279-287` — a URL with no host and no `?host=` query parameter is refused, because such a connection cannot be described to a `.pgpass` file and the password would otherwise have to stay in the argument vector. Unix-socket-style URLs carrying `?host=...` are accepted via `_libpq_host()` at `:170-185`.
- **Permissions are applied at creation.** `backend/app/backup/securetemp.py:135` creates the directory with `mkdir(mode=DIRECTORY_MODE)`; `:158` creates the file with `O_CREAT | O_EXCL` and `FILE_MODE`. `restrict_unix()` at `:107` is a belt-and-braces second step, explicitly documented as never being the only defence. `DIRECTORY_MODE = 0o700` and `FILE_MODE = 0o600` at `:47` and `:50`.
- **ACLs on Windows.** `harden_windows_acl()` at `:79-104` reduces the DACL with `icacls /inheritance:r /grant <user>:(F)`.
- **Cleanup.** `backend/app/backup/pgconn.py:315-319` removes the credential file in a `finally`, so it disappears on success, on tool failure and on an exception from the caller. The pipeline's own `finally` at `backend/app/backup/pipeline.py:295` and `:324` removes the whole work directory.
- **The password is never in the environment.** Only `PGPASSFILE` — a path — is added. `backend/tests/test_backup_pgconn.py:656-664` asserts that no message and no environment value carries the secret.
- **No production URL leakage in messages.** `describe_target()` at `backend/app/backup/guard.py:165-167` emits only host and database name.

## Review area 2 — R-14 PostgreSQL client version pinning and refusal behaviour

**Sound.**

- **The pin is a refusal, never a fallback.** `backend/app/backup/tools.py:173-244` — with a pin, only matching installations are considered; when none match, `find_postgres_tool()` returns `None` (`:236-240`), which `_resolve()` turns into `ExecutableMissing` (`:83-87`). There is no fallback to `PATH` for the pinned case. The docstring at `:28-30` states this explicitly.
- **Numeric comparison.** `version_key()` at `:133-143` compares component by component, so `18.10` sorts above `18.4`. `parse_version_text()` at `:146-157` refuses `dev`, `16.x` and `16beta` rather than guessing. `_version_dir_matches()` at `:160-170` compares the **major** version, so a pin of `16` is satisfied by `PostgreSQL\16.2`.
- **An unparseable pin is a refusal.** `tools.py:204-207` returns `None` rather than silently ignoring the pin.
- **Explicit paths take precedence.** `_resolve()` at `:65-72` returns a configured path when the file exists, and refuses when the configured path does not exist. `resolve_tools()` documents at `:105-106` that the pin "changes the fallback order, it does not override a deliberate choice".
- **Both tools are pinned together.** `resolve_tools()` at `:99-103` applies one pin to `pg_dump` and `pg_restore` together, closing the "dump with 16, restore with 18" surprise.
- **POSIX honours the pin too.** `tools.py:209-216` and `_posix_client_matches_version()` at `:247-261` verify the client's *reported* version on POSIX and return `None` when it does not match, so a pin is never a silent no-op.
- **CI installs the matching client.** `.github/workflows/backend-tests.yml:120-135` installs `postgresql-client-16` from PGDG and puts `/usr/lib/postgresql/16/bin` first on `PATH`; `:140-153` verifies the reported major version against the pin and fails the step on mismatch. `ASALA_BACKUP_PG_CLIENT_VERSION: "16"` at `:44` matches the `postgres:16` service at `:17`.

## Review area 3 — R-10 allow-list and connected-database security boundaries

**Sound, and the naming change is an improvement.**

- **The rename is accurate.** `backend/app/backup/guard.py:133-147` — `_looks_like_a_pooled_host_name()` is a *name* check, and the docstring says so in terms: "This is a **name check, not a connection check** and not a security control."
- **The module header states the real boundary.** `guard.py:12-35` names the two controls explicitly — the allow-lists and `verify_connected_database()` — and explains that the pooled-name check is "a third, redundant layer" that "is **not** the control", and why the function is named the way it is (so nobody later "simplifies" it into a real control or removes it believing it is load-bearing).
- **The controls are implemented as the primary gate.** `resolve_backup_target()` at `:170-235` checks, in order: host present, database present, the pooled-name pre-filter (`:194-200`), the forbidden-remote suffix list (`:202-206`), the database-name pattern (`:208-209`), the database allow-list (`:211-221`), and the host allow-list (`:223-233`). An empty allow-list refuses everything (`:212-216`, `:224-228`).
- **The identity check is real and runs after connecting.** `verify_connected_database()` at `:238-254` reads `SELECT current_database()` and refuses when it differs from the configured name. It is called at `backend/app/backup/pipeline.py:214` (backup) and `:646` (restore).
- **No security behaviour changed.** The rename and the documentation are the only differences; the pre-filter still runs in the same position, and the allow-lists still decide.
- **The stated limitation is honest.** `guard.py:37-46` records plainly that on a transaction-pooling proxy `current_database()` may match while not proving the dump's origin, and that no reliable portable pooler detection exists — and that none is attempted, "because a half-working detection would be a false sense of assurance."
- **The migration guard was not touched.** `git status --porcelain -- backend/migrations/` returns empty. `guard.py:48-53` documents that the two gates are deliberately separate.

## Review area 4 — Backup target guard and restore target guard

**Sound.**

- **The restore target gate runs first.** `backend/app/backup/pipeline.py:589-611` — the target is resolved and refused before the artifact is even read from disk, and before any write-capable operation. `BackupTargetRefused` is translated into `RestoreTargetError` at `:610-611` so the refusal is reported as a target problem.
- **The restore uses the same gate and the same identity check.** `pipeline.py:605-609` calls `resolve_backup_target()`; `:646` calls `verify_connected_database()`. `backend/app/backup/guard.py:71-80` documents this.
- **Separate restore allow-lists, with a safe fallback.** `backend/app/backup/cli.py:194-200` — `ASALA_BACKUP_RESTORE_ALLOWED_DATABASE`/`_HOSTS` when set, otherwise the backup lists. The docstring at `:191-192` states the fallback "is never to `ASALA_DATABASE_URL`, and it is never an implicit 'allow everything'". `backend/app/config.py` confirms `backup_database_url` is a distinct `SecretStr` with no fallback to the application URL.
- **The restore target must be empty.** `pipeline.py:580-586` — a target that already holds tables is refused, because a restore replaces the target's contents.

## Review area 5 — Encryption, manifest integrity, artifact verification and plaintext cleanup

**Sound.**

- **Verification order is correct.** `backend/app/backup/pipeline.py:362-436` — the `.sha256` sidecar is parsed strictly (`:402-405`), must name *this* artifact (`:410-413`, path-confusion protection), and is compared against the artifact's actual bytes (`:416-420`) **before** the manifest is trusted for anything. The manifest is then required to agree with the sidecar (`:433-436`), so a manifest carrying a digest copied from elsewhere cannot make a bad artifact look good. Missing, malformed, ambiguous or mismatched sidecars are failures, not skips.
- **Manifest validation is strict.** `backend/app/backup/manifest.py:70-95` refuses a well-shaped but impossible timestamp (month 13, day 45, hour 99) rather than accepting it on the strength of its shape; `:98-121` does the same for `created_at_utc`.
- **Encryption.** `backend/app/backup/crypto.py` accepts both a standard `age1...` recipient and a post-quantum `age1pq1...` recipient (`RECIPIENT_PATTERN` at `:65`, `PQ_RECIPIENT_PATTERN` at `:62`), and handles the `age-plugin-pq` identity conversion into a temporary file that is removed on every exit path (module docstring `:22-36`).
- **Tool output is never surfaced.** `crypto.py:85-90` — `_run()` captures `age`'s output and never echoes it unfiltered, because age's own errors can echo the recipient it was given. The same discipline applies to `pg_dump`/`pg_restore` at `pipeline.py:695-699` and `:712-717`.
- **Plaintext cleanup.** Backup plaintext is removed in a `finally` at `pipeline.py:295` and `:324`; restore plaintext at `pipeline.py:718-720` ("The plaintext is deleted whether or not the restore worked"). The restore archive is validated with `pg_restore --list` before the real restore at `:688-699`.
- **Version compatibility is checked, never skipped.** `pipeline.py:161-193` refuses when the local `pg_restore` version cannot be determined or parsed; `:636` states the check "is never skipped".
- **The private key never leaves the machine.** `crypto.py:26-28` — it is never printed, never copied anywhere except the temporary conversion file, and never included in a log line or error message.

## Review area 6 — CI workflows, age installation, POSIX permissions, Windows coverage and skip-to-failure behaviour

**Sound.** The workflow was parsed and its structure verified.

- **Three jobs, correct runners.** `.github/workflows/backend-tests.yml` — `backend` on `ubuntu-latest` (`:11-12`), `backup-posix-permissions` on `ubuntu-latest` (`:206-208`), `backup-windows` on `windows-latest` (`:313-315`).
- **Triggers.** Parsed YAML confirms `triggers: ['pull_request', 'push']` and nothing else. No `schedule`, no `workflow_dispatch`, no deployment trigger.
- **`age` is pinned and checksum-verified on both platforms.** Linux at `:85-99` (`v1.4.0`, SHA-256 `63d2f666…867cd`, verified with `sha256sum --check --strict`); Windows at `:343-365` (`v1.4.0`, SHA-256 `127128b0…7b45f`, verified with `Get-FileHash -Algorithm SHA256`). Both are followed by a `Verify age is installed` step (`:103-108`, `:369-376`). The download directory is removed in both cases (`:99`, `:364-365`).
- **Required tools fail rather than skip.** `ASALA_BACKUP_REQUIRE_AGE=1` (`:57`, `:216`, `:321`) and `ASALA_BACKUP_REQUIRE_TOOLS=1` (`:59`). The mechanism is centralised in `backend/tests/conftest.py`: `age_or_skip()` at `:144-161` calls `require_tool()` (`:76-95`) which raises `pytest.fail.Exception` when the tool is required; the same applies to `age_keygen_or_skip()` at `:164-179` and `postgres_tool_or_skip()` at `:224-243`. The variable semantics are documented in a table at `conftest.py:14-18`. Crucially, `age_recipient_or_skip()` at `:182-221` also converts a *keygen parse failure* into a failure rather than a skip, because that is a real defect rather than a missing tool.
- **POSIX assertions run on Linux and a skip fails the job.** `:262-278` runs the permission assertions and then checks `if grep -q "skipped"` — a skipped assertion exits 1. `:284-296` additionally runs four named assertions individually, so each must exist, run and pass, proving the guarantees are not vacuous.
- **Windows coverage retained.** `:382-388` runs the Windows-specific suites (`test_backup_pgconn.py`, `test_backup_pipeline_argv.py`, `test_backup_tool_pinning.py`, `test_backup_pooler_prefilter.py`, `test_backup_guard.py`, `test_backup_secure_temp.py`). This job correctly does *not* assert "no skips", because POSIX mode bits are not meaningful on Windows.
- **`tee` cannot mask a pytest failure.** Linux `:185-190` captures `PIPESTATUS[0]` explicitly; Windows `:396-400` checks `$LASTEXITCODE` after `Tee-Object`.
- **Pass-count floor.** 250 in both jobs (`:194`, `:407`), documented with an instruction to raise it deliberately.
- **PostgreSQL client installed to match the pin.** `:120-135` installs `postgresql-client-${PG_CLIENT_MAJOR}` from PGDG; `:140-153` verifies the reported major version and fails on mismatch. `PG_CLIENT_MAJOR` and `ASALA_BACKUP_PG_CLIENT_VERSION` are both `"16"` (`:44`, `:49`), and the comments at `:37-48` require them to agree.

## Review area 7 — Secret leakage, `.env` files, Git history risks and accidental production URLs

**Clean.**

- **No credential in the new or changed files.** A pattern scan across all 33 new/changed `.py`, `.yml` and `.md` files found no `password = "..."` literal and no `ASALA_BACKUP_DATABASE_URL` assignment. The only URL-shaped matches are inside test files, all built from the single synthetic constant `SECRET = "sup3rs3cret"` at `backend/tests/test_backup_pgconn.py:46` (verified by decoding the raw code points: `83,69,67,82,69,84,32,61,32,34,115,117,112,51,114,115,51,99,114,101,116,34`). These are test placeholders, not credentials.
- **`.env.example` holds only placeholders and non-secret configuration.** Its assigned values are `ASALA_APP_ENV=development`, the CORS origin, two placeholder database URLs, a Cloudinary cloud name, a TOTP issuer, and three numeric limits.
- **Both local credential files are untracked and ignored**, as detailed in M-2.
- **No real production hostname anywhere in the working tree.** A scan of every tracked and untracked file for a full Neon hostname returned exactly one hit: `ep-scratch-branch.ap-southeast-1.aws.neon.tech` at `backend/.env.example:60`, which is a documentation placeholder.
- **The historical "production host" is a fixture, not the real host.** The earlier working note recorded that "the production hostname appears in commits `a0db568` and `a8967ad`". The actual host fragment in history is `ep-production-fixture0000`, and the commits describe it explicitly as synthetic:

  > A synthetic Neon host: the real production host must never appear in the repository. The test only needs a host that the guard treats as Neon. […] These tests never connect to Neon.

  The paired credentials are the dummy `u:p`, as the earlier probe recorded. **No live production username or password was found in any commit.**
- **The prior probe failure was an encoding artefact, not a finding.** The `UnicodeDecodeError` under the Windows charmap codec was a probe defect; the narrower UTF-8-with-replacement probe completed, and the conclusion above is based on that and on the direct history inspection in this review.
- **No secret was produced or activated.** No key was generated, no workflow scheduled, nothing deployed or pushed.

## Review area 8 — Migration guard and production safety

**Sound and deliberately out of scope.**

- `backend/migrations/guard.py` is **unmodified** by this work — `git status --porcelain -- backend/migrations/` is empty.
- The backup gate is a **separate** module that does not import the migration guard, and says so at `backend/app/backup/guard.py:48-53`: the two have different risk profiles and "reusing the migration gate would mean weakening or complicating a guard that is already in place."
- The migration guard itself fails closed: `resolve_target()` refuses a missing host (`:119`), a missing database (`:121`), a pooled host (`:126-127`), an unusable database name (`:132-133`), an unset allow-list (`:138-139`), an unlisted database (`:143-145`) and a host that is neither local nor an authorised Neon host (`:164-165`).
- **No migration was run** during this review, and no production database was contacted.

---

## Tests and checks still missing

**Already covered and passing.** The backup security suites are the heart of this change and they are well covered: `.pgpass` escaping and the credential-file lifecycle, the R-14 pinning matrix, the R-10 pre-filter and allow-lists, the backup and restore target gates, artifact integrity, secure temporary files, the CLI, and the encrypted pipeline.

**Verification performed in this review:**

| Check | Result |
|---|---|
| Full backend suite | **1082 passed, 406 skipped, 5 warnings** (32.2 s) |
| Backup suites (11 files) | **319 passed, 40 skipped** (27.2 s) |
| Focused: pgconn, tool pinning, pooler pre-filter, guard | **97 passed, 2 skipped** |
| Workflow YAML parse | 3 jobs, triggers `['pull_request', 'push']` only |
| `.pgpass` escaping vs upstream libpq docs | Implementation correct; R-12 report wrong |
| `plan_connection` vs `connection_arguments` runtime comparison | Identical dbname; `plan_connection` creates no file, sets no `PGPASSFILE` |
| Live `.pgpass` content | 5 fields, contains the real secret, not the `***` mask |
| Production hostname in working tree | Only `ep-scratch-branch` (a placeholder) |
| Production hostname in history | Only `ep-production-fixture0000` (an explicitly synthetic fixture) |
| Migration guard modified? | No — `git status -- backend/migrations/` empty |

**Still missing or recommended:**

1. **Exact-`dbname` contract test** for `plan_connection()` — see M-1. This is the regression gap that let H-2 sit undetected.
2. **A test that pins `plan_connection()` vs `connection_arguments()`** — that only the latter creates a credential file and sets `PGPASSFILE`.
3. **A CI job that proves `ASALA_BACKUP_REQUIRE_TOOLS=1` actually fails.** The mechanism is implemented in `conftest.py` and the earlier work recorded a local run producing "10 failed, 291 passed, 25 skipped, 33 errors" with the tools absent, but that behaviour is **not asserted in the workflow itself** — no CI step runs the backup suite with the tools hidden and asserts that it fails. The skip-to-failure path is therefore only verified by the code path itself, not by CI.
4. **A CI job that proves `ASALA_BACKUP_REQUIRE_AGE=1` actually fails.** Same gap as item 3, for `age`.
5. **Windows `ASALA_BACKUP_REQUIRE_TOOLS=1`** — see L-3.
6. **CI verification of the PGDG install path.** The `postgresql-client-16` installation and the Windows `age` PowerShell installation have never been executed on a GitHub runner. Both are the most likely first-run failure points. Watch the first Actions run.
7. **No test covers the `plan_connection` hostless-URL refusal.** `connection_arguments()` refuses it (`pgconn.py:279-287`); `plan_connection()` has no equivalent check and no test.

---

## Is this safe to commit and open as a PR?

**Yes.**

The security controls are implemented correctly. The two areas this review examined most rigorously — the `.pgpass` escaping and the credential-file lifecycle — are both right, verified against PostgreSQL's own documentation and against runtime probes of the real code path. The password never reaches an argument vector or the environment; it lives only in a file created with restrictive permissions and removed on every exit path. The target guards fail closed on explicit allow-lists and on a post-connection identity check. The encryption and artifact-integrity paths refuse rather than skip on every ambiguous input. The CI changes remove the silent-skip failure mode that this whole branch exists to fix.

**Both High findings are documentation and dead-code defects, not security holes in the shipped path.** H-1 is a wrong description of correct code. H-2 is an exported function with no callers whose contract it cannot meet; it does not leak anything and the live path is unaffected.

**Recommended before staging:**

1. Fix `docs/BACKUP_R12_IMPLEMENTATION_REPORT.md:89-95` (H-1) and remove the false `fe-connect.c` provenance claim.
2. Delete `plan_connection()` and its `__all__` entry, or implement it properly (H-2, L-1).
3. Delete `backend/_review_probe.py` (M-3).
4. Delete `backend/.env.backup-before-local` (M-2) — optional, it is already ignored.
5. Add the exact-`dbname` and `plan_connection`-vs-`connection_arguments` regression tests (M-1).

Items 1–3 are quick and worth doing in this PR. Item 4 is hygiene. Item 5 can follow, though it is the test that would have caught H-2.

**One caveat on the PR itself:** the branch is `feature/backup-local-tooling`, based on `9cea662` (`main`). The working tree contains only backup work — no unrelated changes are mixed in — so the PR will be clean.

---

## Must remain disabled before production launch

None of the following may be enabled until the backup tooling has been deliberately re-approved for production use. Each is currently **off**, and the review verified that each is off.

1. **Remote and production backup targets — must stay refused.**
   `FORBIDDEN_HOST_SUFFIXES` (`backend/app/backup/guard.py:96-104`) refuses `.neon.tech`, `.neon.build`, `.onrender.com`, `.render.com`, `.amazonaws.com`, `.azure.com` and `.database.windows.net` regardless of the allow-list. The current phase is **LOCAL-ONLY by definition**. Removing or widening this list requires a separate, explicit, owner-approved change.

2. **The pooled-host and the transaction-pooling-proxy caveat — must not be treated as solved.**
   The name check (`guard.py:133-147`) is a redundant pre-filter, not a control. The residual limitation recorded at `guard.py:37-46` still holds: behind a transaction-pooling proxy `current_database()` can match while not proving which database the dump came from. Do not point the tool at a pooler on the strength of the name check.

3. **`ASALA_BACKUP_DATABASE_URL` must never be sourced from `ASALA_DATABASE_URL`.**
   The application URL is the one that points at production. `backend/app/config.py` gives the backup URL its own `SecretStr` with no fallback. Keep it that way.

4. **No scheduled backup workflow — must stay absent.**
   The workflow triggers are `push` and `pull_request` only, verified by parsing the YAML. Do not add a `schedule` trigger, and do not add `workflow_dispatch` for a backup job, until the operator-side runbook, retention, storage destination and alerting are all in place and approved.

5. **No production restore target — must stay refused.**
   Restores currently target a disposable local database. `ASALA_BACKUP_RESTORE_ALLOWED_DATABASE` / `_HOSTS` must not be pointed at production. The "target must be empty" check (`pipeline.py:580-586`) is the only thing standing between a restore and a destroyed database.

6. **The local-only phase restriction in `backend/app/backup/guard.py` — the whole module.**
   This gate is deliberately separate from the migration guard and was written for a local-only phase. Do not reuse or weaken it as production backups are introduced.

7. **Do not lower or remove the backup-suite pass-count floor** without raising it deliberately in the same change — a collapsed suite must not be able to look like a passing one.

8. **Do not weaken `ASALA_BACKUP_REQUIRE_AGE` / `ASALA_BACKUP_REQUIRE_TOOLS` in CI**, and do not introduce an `age` or PostgreSQL-client install that is not pinned and checksum-verified. The unpinned, unverified download path is exactly what the CI change removes.

9. **Do not store the age private identity in the repository, in a CI log, or in a workflow variable.** The identity file is an operator-side secret and must stay outside the repository. The CI jobs deliberately install only the `age` and `age-keygen` *binaries* and generate disposable test keypairs at runtime.

10. **Do not enable the migration guard's production authorisation path** as part of this work. `backend/migrations/guard.py` is unmodified and must stay that way; the backup tooling does not and must not grant itself migration rights.

---

*This review was read-only. No repository file was modified in its production of this report other than the creation of this document. No commit, push, deployment, migration, key generation, scheduled workflow or remote-database connection was performed.*
