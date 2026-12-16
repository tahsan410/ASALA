# Backup Operations

How ASALA's PostgreSQL database will be dumped, encrypted, uploaded to Dropbox,
verified, retained and restored - and what must be true before any of it runs
against production.

> **Status: Phase 1 (LOCAL-ONLY) IS IMPLEMENTED AND TESTED. Production backup
> is NOT implemented.**
>
> **No production backup currently exists.** Production data still has **zero**
> copies outside Neon. The tooling in this phase refuses every remote
> database by design.
>
> **What Phase 1 implements**, on a local, disposable database only:
>
> - `backend/app/backup/` - the backup module.
> - `pg_dump` in custom format, age encryption, a SHA-256 sidecar and a
>   metadata manifest.
> - A **fail-closed target guard** that refuses every remote, pooled and
>   unlisted database, and never falls back to `ASALA_DATABASE_URL`.
> - A `verify` command and a `restore` command that restores into a separate
>   disposable database and compares the schema and the row counts.
> - 46 automated tests, including a real dump -> encrypt -> decrypt ->
>   restore drill against a local PostgreSQL.
>
> **What Phase 1 does NOT implement**, and what still has to be built:
>
> - **Dropbox upload: not implemented.**
> - **The GitHub Actions workflow: not implemented.** No workflow file exists
>   and no schedule is active.
> - **Production backup: not implemented.** The guard refuses every remote
>   host.
> - **The retention pass: not implemented.** The daily/weekly promotion and
>   the safe deletion rules are specified in section 7 and not built.
> - **The production restore drill: not performed.** The drill in section 9
>   has been run against a **local** database only.
>
> **The existing Dropbox connectivity probe is not a database backup.**
> `.github/workflows/dropbox-check.yml` uploads a three-line text file
> (`asala-check.txt`), compares its SHA-256 and deletes it. It never connects
> to a database and never moves a row. It proves that the Dropbox App Folder
> credentials work. It proves nothing about backups.
>
> **Nothing here is production-ready.** A backup produced by this phase has
> been restored from a **local disposable database**. It has never been
> taken from, or restored into, production.
>
> This document follows the structure and the tone of
> `docs/TRACKING_RETENTION_OPERATIONS.md`, and it is bound by the same
> discipline: planned is marked planned, implemented is marked implemented, and
> neither is ever implied by the other.

---

## 1. Purpose, scope and non-goals

### Purpose

To give ASALA a recoverable copy of its production PostgreSQL database, stored
off-platform, encrypted, verified, retained on a known schedule, and proven
restorable by an actual drill rather than by an assumption.

### Scope

This document specifies:

- The backup pipeline, from `pg_dump` to a verified artifact in a Dropbox App
  Folder.
- The encryption scheme and the offline custody of the private key.
- The artifact naming and the manifest format.
- The retention policy and the rules that make deletion safe.
- The restore procedure, and the drill that proves it works.
- The failure handling, the GitHub Actions shape, and the cost.
- The owner approval gates that must all be closed before a schedule is
  activated.

### Non-goals

- **Not a point-in-time recovery system.** This is a scheduled dump, not a
  transaction log. A dump cannot recover a database to an arbitrary moment
  between two backups. Recovering to a point in time is Neon's business, and
  it is listed below as an unresolved question.
- **Not a replication or failover setup.** There is no standby database and no
  automatic failover. A restore is a manual, deliberate operation.
- **Not a schema-only export.** The dump is a full custom-format dump
  including data. A SQL-schema-only export would not be a backup.
- **Not a replacement for the migration safety gate.** The backup path is a
  *read* path against the database. It does not modify the migration guard,
  and the guard does not protect the backup job. The backup job needs its own
  safety gate - see section 13.
- **Not a substitute for Neon-side protection.** A backup stored only inside
  Neon shares the fate of Neon. The whole point of this design is an
  off-platform copy.
- **Not an application feature.** No application code, model, schema, endpoint
  or migration is changed by this work.

---

## 2. Current state of the repository

This section is a factual inventory. It is the baseline the rest of the
document is measured against.

| Capability | State | Where |
|---|---|---|
| `pg_dump` / `pg_restore` invocation | **Implemented and tested** | `backend/app/backup/pipeline.py`. Real `pg_dump --format=custom`, real `pg_restore`. |
| Backup command or module | **Implemented and tested** | `backend/app/backup/`. |
| Encryption (age) | **Implemented and tested** | `backend/app/backup/crypto.py`. Real `age` encryption and decryption. |
| Manifest / checksum of a dump | **Implemented and tested** | `backend/app/backup/manifest.py`. SHA-256 sidecar plus a JSON metadata manifest. |
| Local artifact storage | **Implemented and tested** | `backend/app/backup/pipeline.py`. Deterministic names in a chosen directory. |
| Artifact verification | **Implemented and tested** | `verify_artifact()`. Checks the checksum, the manifest digest and the manifest size. |
| Restore into a disposable database | **Implemented and tested** | `restore_backup()`. The target is gated by the same fail-closed guard as a backup source, the connected database's identity is checked, and a target that already holds tables is refused. |
| Fail-closed target guard | **Implemented and tested** | `backend/app/backup/guard.py`. Refuses remote, pooled and unlisted targets. It guards **both** directions: the backup source and the restore target. The authoritative controls are the allow-lists and the connected identity check; the pooled-host check is a defence-in-depth pre-filter on the host's name. See "The backup target boundary". |
| Private temporary material | **Implemented and tested** | `backend/app/backup/securetemp.py`. The temporary directory and every file in it are private to the running user from the moment they are created - `0o700`/`0o600` on Unix, a reduced DACL on Windows. |
| Identity conversion cleanup | **Implemented and tested** | `backend/app/backup/crypto.py`. The converted private key is owned by a context manager and removed on every exit path, including an exception raised by the caller. |
| Authoritative checksum sidecar | **Implemented and tested** | `backend/app/backup/pipeline.py`. The `.sha256` digest must be the SHA-256 of the artifact's exact bytes, checked before the manifest is trusted. A manifest cannot launder a tampered artifact. |
| Enforced manifest fields | **Implemented and tested** | `backend/app/backup/manifest.py`. Every documented field is checked for presence, type, format and value, and the manifest must describe the artifact it sits beside. |
| Restore drill | **Implemented and tested LOCALLY** | `backend/tests/test_backup_pipeline_pg.py`. A real drill against a **local disposable** database. |
| Dropbox upload of a database | **Not implemented** | Only the text-file probe exists. |
| Backup retention | **Not implemented** | The daily/weekly promotion and the deletion rules in section 7 are specified, not built. |
| Backup workflow | **Not implemented** | No workflow dumps a database. |
| Schedule | **Not activated** | The only `schedule:` in the repository is the commented-out tracking sweep. |
| Failure notification | **Not implemented** | No workflow in the repository configures a notification channel. |
| `asala_backup` database role | **Not implemented** | Described in `docs/DB_SCHEMA.md` section 13 and `docs/MIGRATIONS.md` section 9, but no migration creates it. `docs/MIGRATIONS.md` states plainly: "Roles and grants are not created." |
| **Production backup** | **Not implemented** | The guard refuses every remote host. A production target needs a separate, explicit, owner-approved change. |
| **Production restore drill** | **Not performed** | The drill has only ever run against a local disposable database. |
| Dropbox connectivity | **Implemented and proven once** | `dropbox-check.yml` ran manually on 2026-11-13 and succeeded. The three Dropbox secrets exist. |

**What Phase 1 proved.** The automated tests include a real drill: a local
database is dumped with `pg_dump`, encrypted with `age`, verified, decrypted
and restored into a **separate, empty, disposable** database, and the
restored schema and every table's row count are compared against the source.
The drill also proves that a corrupted artifact is refused before anything is
written, that the wrong key fails, and that the plaintext dump is deleted
after every run.

**What Phase 1 did not prove.** The drill has never touched production. It
says nothing about a Neon dump, a production-sized database, a Dropbox
upload, or a restore into a live environment.

**What exists that is reusable.** Three things are real and should be reused
rather than reinvented:

1. `.github/workflows/dropbox-check.yml` already contains a working Dropbox
   OAuth refresh-token exchange, an upload, a download, a checksum comparison
   and a delete, against the App Folder root. The backup workflow will use the
   same token flow and the same secret names.
2. `backend/migrations/guard.py` is the project's proven model for a
   fail-closed, target-bound authorization gate. The backup gate in
   `backend/app/backup/guard.py` was written against that model and does not
   modify or import it.
3. `app.db.redact()` removes the database URL and password from any text
   before it is printed. The backup command uses it for the same reason
   the sweep does.

---

## 3. Backup architecture

### The pipeline

```
PostgreSQL (production, read-only)
        |
        |  pg_dump --format=custom --no-owner --no-acl
        v
   asala-<timestamp>.dump          (plaintext, on the runner only)
        |
        |  age --encrypt --recipient <public key> --output
        v
   asala-<timestamp>.age           (encrypted)
        |
        |  sha256sum
        v
   asala-<timestamp>.age.sha256
        |
        |  Dropbox upload to the App Folder
        v
   /daily/ or /weekly/ in the App Folder
        |
        |  download back + sha256sum + compare
        v
   REMOTE VERIFIED
```

Each stage is described below.

### Stage 1 - the dump

`pg_dump` in **custom format** (`-Fc`). Custom format is not plain SQL: it is
a compressed, indexed archive that `pg_restore` can read selectively and that
`pg_restore --list` can inspect. It is the right format for this job because
it is compact and because it lets a restore drill extract and verify schema
and data separately.

The dump must be taken with:

| Flag | Why |
|---|---|
| `--format=custom` | Compressed, restorable archive; supports `--list`. |
| `--no-owner` | The dump must not try to restore the role that made it. Ownership is reassigned on restore. |
| `--no-acl` | The dump must not carry grants to roles that may not exist on the target. |
| `--file <path>` | Write to a file. Never let `pg_dump` write to stdout, where it could end up in a log. |

**The dump is a read.** `pg_dump` issues `SELECT` and reads the catalog. It
does not modify the database, and it must never be run through a path that
could issue DDL. It is nevertheless a production access, so the same
discipline as every other production path applies: it needs an explicit,
target-bound authorization (section 13).

**Plaintext on disk is a real risk.** Between `pg_dump` and `age`, the dump
exists as a plaintext file in the runner's temporary directory. The workflow
must therefore:

- Write it only to the runner's own temporary directory (`$RUNNER_TEMP`),
  never to the checkout directory, so it cannot be swept up by a later build
  step or uploaded as a workflow artifact by accident.
- Delete it immediately after encryption, and delete it again on failure paths.
- Never print it, never `cat` it, never include it in a workflow artifact
  upload.
- Never write it to a location that persists between jobs.

**This is implemented in Phase 1.** See "Private temporary material" below:
the temporary directory and every file in it are private to the running user
from the moment they are created, and they are removed on every exit path.

### Private temporary material

The local tooling keeps two kinds of sensitive material on disk while it
works: the **plaintext dump** and, when a post-quantum identity is used, the
**converted private key**. Both are handled by `app.backup.securetemp`.

**The restriction is applied at creation, not afterwards.** Creating a file
and then calling `chmod` on it leaves a window in which the file is
world-readable, and a local attacker can win that race. So:

- on **Unix**, the directory is created with `mkdir(mode=0o700)` and the file
  with `os.open(O_CREAT | O_EXCL, 0o600)`, so the item is never visible to
  another user at any point. A `chmod` follows only to defeat an unusually
  permissive process umask;
- on **Windows**, POSIX mode bits are meaningless - `os.chmod` does not
  change a Windows DACL at all - so the restriction is a real access control
  list. The item's DACL is reduced to the current user with
  `icacls /inheritance:r /grant <user>:(F)`, and the directory is granted
  `(OI)(CI)(F)` so its children inherit the restriction.

Windows hardening is best-effort: if `icacls` is unavailable the item still
inherits the already-private DACL of the per-user temporary directory, and the
backup is not failed over it. The temporary directory is always inside the
per-user temporary directory, never a shared one.

**Cleanup is guaranteed.** The converted identity is owned by a context
manager (`app.backup.crypto.prepared_identity`), so it is removed when the
block ends - on success, on failure, and on an exception raised by the
caller inside the block. The dump work directory is removed in a `finally`
block on every path.

### The password never reaches the command line

`pg_dump` and `pg_restore` are given a connection string. If that string
carries the password, the password becomes a **command-line argument**, and
on Linux and macOS every local account can read `/proc/<pid>/cmdline` while
the command runs. For a real database that window is minutes long.

**There is no command-injection risk.** The command is passed to
`subprocess.run` as an argument list, never through a shell, so the URL is
never interpreted by one.

**The password is moved out of the argument vector.** libpq reads a password
from a `.pgpass` file when the connection string does not carry one, and the
path to that file is given in the `PGPASSFILE` environment variable. So the
tool:

- passes a **passwordless** connection string as `--dbname`;
- puts the **path** to a credential file in the environment - never the
  password;
- lets libpq read the password from that file.

The credential file is written inside the same private work directory as the
plaintext dump, so it is created with the same restrictions and disappears
with the directory.

| Property | Value | Why it matters |
|---|---|---|
| File mode on Unix | `0600`, applied **at creation** | libpq checks the mode and **ignores the file entirely** if the group or other has any access. A loose file means the backup silently cannot authenticate. |
| DACL on Windows | reduced to the current user | libpq makes no permission check on Windows, because it assumes the containing directory is protected. `app.backup.securetemp` makes that true. |
| Location | inside the private work directory | The file is never written to a shared location. |
| Lifetime | one command | It is removed when the command finishes, and on every failure path. |
| Escaping | libpq's own rules | A `:` or `\` inside **any** field, including the password, is escaped with `\`; a `*` in a matched field stays a wildcard and is deliberately left unescaped; a `*` in the password field is literal. |

**The escaping rules are PostgreSQL's own documented ones**, taken from the
libpq manual, **32.16 The Password File** (`libpq-pgpass.html`): *"Each of
the first four fields can be a literal value, or `*`, which matches anything.
[…] If an entry needs to contain `:` or `\`, escape this character with
`\`."* The password is the remainder of the line after the last **unescaped**
colon, which is exactly why a `:` inside the password must be escaped — an
unescaped one would split the password at the wrong place.

The password field is de-escaped by libpq after the line has matched, so a
`*` in a password is already literal and needs no escaping of its own.

**Nothing about the operator's workflow changes.** The password stays in
`ASALA_BACKUP_DATABASE_URL` exactly as before. A URL that carries no
password at all - because the operator already uses `PGPASSFILE` or a
connection service file - is passed through untouched, and no credential
file is created.

**A URL with no host is refused.** libpq does not consult a `.pgpass` file
for a connection with no host, so the password would have to stay in the
argument vector. Rather than allow that, the backup is refused.

This is implemented in `backend/app/backup/pgconn.py`.

### Stage 2 - encryption

The dump is encrypted with **age** before it leaves the runner. See section 4.

```
age --encrypt --recipient age1... --output asala-<timestamp>.age asala-<timestamp>.dump
```

`age` is chosen because the private key is a single small file that is
genuinely practical to print and store on paper, which is what the project's
backup decision requires. It has no passphrase-vs-keyfile ambiguity, no
keyring, and no agent process to keep alive.

### Stage 3 - the manifest

A sidecar `.sha256` file carries the SHA-256 of the **encrypted** artifact.
Hashing the ciphertext rather than the plaintext is deliberate: the
ciphertext is what is stored remotely, so this is the hash of the thing whose
integrity actually matters, and it is checkable without the private key.

The file is in the standard `sha256sum` format, so it can be checked with
`sha256sum -c` on any machine:

```
<64 hex chars>  asala-2026-12-20T031500Z.age
```

**The `.sha256` sidecar is the authoritative integrity record.** The
verification order is deliberate:

1. the sidecar must exist, and must parse strictly - exactly one line, a
   64-character lower case hex digest, and a **plain file name** (no
   directory separator, no drive letter, no `..`);
2. the sidecar must name **this** artifact and no other;
3. the sidecar's digest must be the SHA-256 of the artifact's **exact bytes**
   - this is the authoritative check;
4. the manifest must then agree with the sidecar, with the bytes on disk,
   and with the artifact's own name.

Because the sidecar is checked against the bytes *before* the manifest is
trusted for anything, **a manifest cannot make a bad artifact look good.**
An attacker who can edit the manifest but not the sidecar still cannot make
a tampered artifact verify.

A missing, malformed, ambiguous or mismatched sidecar is a **failure, not a
skip**. An artifact whose checksum cannot be checked is not a backup.

### Stage 4 - the upload

The encrypted artifact and its `.sha256` sidecar are uploaded to the Dropbox
App Folder. The upload uses the same OAuth refresh-token flow as
`dropbox-check.yml`, and it writes to a **path inside the App Folder**, not
to the App Folder root - the probe's root path is not where backups belong.

### Stage 5 - remote verification

This stage is what separates a backup from a hope.

After the upload, the job **downloads the artifact back from Dropbox** and
re-computes its SHA-256, comparing it against the manifest. Only if the
downloaded bytes hash to the recorded value does the artifact count as
verified.

This is deliberately the same round-trip pattern the Dropbox probe already
uses, at a much larger scale, and it is what `docs/DECISIONS.md` demands:
> "A backup counts as tested only after an upload, an integrity check and a
> restore drill succeed."

**A backup that is uploaded but not verified is not a backup.** If the
round-trip check fails, the artifact is quarantined for inspection and never
counts toward retention.

### What the job must never do

- Never print the database URL, the password, the age private key, the age
  passphrase, or the Dropbox access token.
- Never upload the plaintext dump, even "just to be sure".
- Never upload the private key. Ever. The private key does not exist on the
  runner.
- Never delete a remote artifact that has not been verified.
- Never leave a plaintext dump on the runner when the job ends.

---

## 4. Encryption and offline private-key recovery

### The scheme

age, with a **keypair**, not a passphrase.

| Item | Where it lives | Who can read it |
|---|---|---|
| age **public** recipient key | A GitHub Actions repository secret (planned) | The backup job. It cannot decrypt anything. |
| age **private** identity key | **Offline only**, under the owner's control | The owner, and whoever holds the owner's printed recovery copy. |

**The private key must never reach GitHub, Dropbox, the repository, a log, or
a workflow artifact.** It is not a secret in the repository's secret store; a
secret store is the wrong place for it, because a secret store that is
compromiseable is exactly what the private key is meant to survive.

The public key is safe to store as a repository secret precisely because it
cannot decrypt. The workflow needs it to encrypt; it never needs the private
key, because the workflow never decrypts. **Restoration is a manual,
out-of-band operation.**

### The keypair is not generated in this task

Neither key exists yet, and neither is generated as part of writing this
document. Key generation is a deliberate owner action, because the moment the
private key exists it becomes the single most important secret in the
project, and it must be generated on a machine the owner controls, with the
recovery copy created at the same moment.

The planned procedure, for the owner's approval:

```
# On the owner's own machine, NOT on a CI runner.
age-keygen -o asala-backup-key.txt
```

`age-keygen` prints the public key (`age1...`) and writes the private key to
the file. The owner then:

1. Stores `asala-backup-key.txt` in a secure location - a password manager
   secure note, an encrypted offline file, or a safe.
2. Creates a **printed recovery copy** of the private key and stores it
   securely, physically, separately from the online copy.
3. Records the **public** key for entry into the repository secret store.
4. Confirms the private key file is not in the repository, not in a
   `.gitignore`-exempt location, and not synced to any cloud service.

**Verification of the pair** (the owner's own step, offline):

```
# Encrypt a test file to the public key.
echo "asala backup key check" > keycheck.txt
age --encrypt --recipient age1... --output keycheck.txt.age keycheck.txt

# Decrypt with the private key and compare.
age --decrypt --identity asala-backup-key.txt keycheck.txt.age | diff - keycheck.txt
```

The two must match. If the round trip fails, the keypair is not usable and no
backup workflow may be enabled.

### Recovering the private key

If the private key file is lost and the printed copy is unavailable, **every
existing backup is permanently unreadable.** There is no recovery path: age is
not built with an escrow, and the design deliberately has no second copy in
any automated system. This is the accepted risk of the offline-key design, and
it is why the printed recovery copy is a requirement, not a suggestion.

Losing the key is therefore a **restore-stopping incident** in its own right,
independent of whether the database is healthy. The response is in section 14.

---

## 5. Dropbox folder structure and artifact naming

### Folder structure

```
App Folder (ASALA)
├── daily/
│   ├── asala-2026-12-20T031500Z.age
│   └── asala-2026-12-20T031500Z.age.sha256
└── weekly/
    ├── asala-2026-12-20T031500Z.age
    └── asala-2026-12-20T031500Z.age.sha256
```

**There is one artifact per backup, stored once.** A weekly backup is a
**promotion** of an existing daily artifact - the same file is *moved* from
`daily/` to `weekly/`, not copied and not re-created. This is what the
retention requirement asks for: no unnecessary duplicate storage. Moving
rather than copying keeps the artifact count at the target of 11 and avoids
paying Dropbox storage twice for the same bytes.

A weekly backup and a daily backup are therefore the *same artifact* at
different points in its life: it starts in `daily/`, and if it is selected as
a weekly it is moved into `weekly/`.

### Artifact naming

```
asala-<UTC timestamp>.age
asala-<UTC timestamp>.age.sha256
asala-<UTC timestamp>.age.meta.json
```

The timestamp is **UTC**, in `YYYY-MM-DDTHHMMSSZ` form, and it is the moment
the dump was taken - not the moment it was uploaded. The format is
sortable lexically, so the newest artifact in a folder is simply the last one
by name, and no timestamp parsing is needed to find it.

**The name is one contract.** `backend/app/backup/manifest.py` holds a single
pattern, `ARTIFACT_NAME_PATTERN`, which is what `is_artifact_name()` and
`artifact_timestamp()` use, and what the restore's "this manifest describes
this artifact" check uses. The pattern matches the name the backup actually
produces - `asala-<timestamp>.age` - so a name check can never disagree with
the naming code.

A name is refused when it is not exactly that: a wrong extension, a
malformed timestamp, a different prefix, or a sidecar name. The sidecars are
not artifacts.

**The timestamp must be a real moment, not just a well-shaped one.** A regex
can say that `2026-13-45T999999Z` looks like a timestamp, but the calendar
says otherwise: there is no month 13, no day 45 and no hour 99. Such a name
is refused. The same rule applies to the manifest's `created_at_utc`, and the
two are parsed by **one** function each, so the artifact name and the
manifest can never disagree about what counts as a real timestamp. February
29th is accepted in a leap year and refused in a common one.

The format itself is unchanged: UTC, `YYYY-MM-DDTHHMMSSZ` in the file name
and `YYYY-MM-DDTHH:MM:SS+00:00` in the manifest.

The `.age` extension is deliberate and has a second job: `.gitignore`
already carries the pattern `*.age` alongside `*.dump` and `*.dump.*`, so an
encrypted artifact is ignored even if it is written inside the working tree by
mistake. (Verified: `git check-ignore` matches `*.age` for an
`asala-....age` name.) The plaintext `.dump` is covered by `*.dump`.

### The manifest sidecar

Each artifact has exactly one sidecar, `.sha256`, containing the SHA-256 of
the encrypted artifact in `sha256sum` format. There is no separate JSON
manifest file in the folder: the sidecar *is* the manifest, and it travels with
the artifact it describes. Section 6 covers the metadata that the sidecar
does not carry.

---

## 6. Backup metadata and manifest fields

The `.sha256` sidecar carries the integrity hash. It does not carry the
context a human needs to decide whether a backup is usable, so that context
must also be recorded. Two places are available:

| Location | What it is | Mutability |
|---|---|---|
| The workflow run log | The structured run record | Append-only, kept by GitHub |
| The artifact's extended attributes / metadata | A small JSON sidecar | Written once at creation |

**Planned manifest fields.** The backup command will write a `.meta.json`
sidecar next to the `.sha256`, holding only non-sensitive facts:

| Field | Meaning | Why it matters |
|---|---|---|
| `schema_version` | The manifest format version | So an old manifest is not misread by new tooling |
| `created_at_utc` | When the dump was taken | Matches the timestamp in the filename |
| `source_host` | Host label of the source database | Which database this came from |
| `source_database` | Database name | Which database this came from |
| `pg_dump_version` | The `pg_dump` client version | A dump can only be restored by the same or a newer `pg_dump`; this is the check that prevents a version mismatch at restore time. **Asserted at restore** - the restore compares it against the local `pg_restore` and refuses when the local one is older |
| `dump_format` | `custom` | Asserted at restore |
| `dump_size_bytes` | Size of the plaintext dump | Growth signal |
| `artifact_size_bytes` | Size of the encrypted artifact | The storage cost |
| `artifact_sha256` | The hash of the encrypted artifact | Duplicated from the sidecar so a single file is self-describing |
| `age_recipient` | The **public** recipient key used | Confirms which key a restore needs |
| `dump_completed` | `true` only if `pg_dump` exited 0 | A truncated dump must never look complete |
| `upload_verified` | `true` only after the round-trip check passed | The "this is a real backup" flag |

**These fields are enforced, not merely recorded.** A manifest is read
strictly, and every field above is checked before the artifact is decrypted
or restored:

| Rule | What is refused |
|---|---|
| `schema_version` | Any version other than the supported one, and any version that is not an integer |
| Every field present | A manifest missing any field above |
| No unknown fields | A manifest carrying a field this version does not define - it could be a required field under a newer schema |
| Types | A string where an integer belongs, an integer where a string belongs, a string where a boolean belongs. A boolean is **not** accepted as an integer |
| `created_at_utc` | Anything that is not a UTC timestamp in `YYYY-MM-DDTHH:MM:SS+00:00` form, and anything that is **not a real moment** - month 13, day 45 and hour 99 are all refused |
| `pg_dump_version` | Anything that is not a `pg_dump` version line. The version is also **compared against the local `pg_restore`** at restore time - see below |
| `source_host`, `source_database`, `pg_dump_version`, `age_recipient` | An empty or whitespace-only value |
| `dump_format` | Any value other than `custom` |
| `artifact_sha256` | Anything that is not a lower case SHA-256 digest |
| `dump_size_bytes`, `artifact_size_bytes` | A negative value |
| `dump_completed` | `false` - a dump that did not complete is not a usable backup |
| `artifact_size_bytes` | A value that is not the artifact's size on disk |
| `artifact_sha256` | A value that is not the digest of the artifact's bytes, and not the digest the sidecar recorded |
| `created_at_utc` | A moment that does not match the timestamp in the artifact's own name |

The last rule is what makes the manifest describe **this** artifact. A
manifest copied from another backup is refused rather than half-believed.

**What must never appear in a manifest, a log, or a filename:** the database
password, the database URL, the age private key, the age passphrase, the
Dropbox access token, the refresh token, or any customer data. A manifest is
stored in a synced cloud folder and is read by people; it carries facts about
backups and nothing else.

**A row count is deliberately not in the manifest.** Row counts are compared
during the restore drill (section 8), not recorded at backup time, because a
row count taken at backup time is a moving target and comparing it against a
restored database only proves the two were taken at the same moment. The
drill compares the restored database against a *recorded* baseline instead.

---

## 7. Retention rules and safe deletion policy

### The policy

Owner-approved for this document:

| Tier | Count | Meaning |
|---|---|---|
| Daily | **7** | The most recent 7 daily backups. |
| Weekly | **4** | The most recent 4 weekly backups. |
| **Total** | **11** retained backup artifacts. |

The total is 7 + 4 = 11 because the daily and weekly tiers hold **disjoint**
sets of artifacts - a weekly artifact is moved out of `daily/` when it is
promoted (section 5), so no artifact is counted twice and no bytes are stored
twice.

### How a daily becomes a weekly

The promotion rule, as required:

1. A backup is created daily into `daily/`.
2. The oldest daily backup becomes a **weekly candidate** when it is the
   **newest backup of its ISO week** - that is, the last daily backup taken
   within that ISO week (Monday to Sunday, UTC).
3. When a candidate is selected, the artifact **and** its `.sha256` sidecar
   are **moved** from `daily/` to `weekly/`. It is not copied.
4. A candidate that has already been promoted is not promoted again.
5. Promotion happens only for an artifact that **passed integrity
   verification**. An unverified artifact is never promoted, never counted,
   and never deleted.

Consequences of this rule:

- Exactly one artifact per ISO week is promoted, so the weekly tier grows at
  one per week and holds 4 artifacts covering roughly 4 weeks.
- The daily tier holds the most recent 7 *unpromoted* daily artifacts.
- Because promotion moves the file, the storage cost is one artifact per
  backup, not two. The "11 retained artifacts" is a true storage count.

**Edge case: a week with no successful backup.** If a week produced no
verified backup, it produces no weekly artifact. The weekly tier then holds
fewer than 4 artifacts, and that gap is itself a signal - it means a backup
failed during that week. The gap must not be filled with an unverified
artifact.

### Safe deletion policy

Deletion is the most dangerous part of a backup system, because it is the only
part that can destroy a good copy. The rules:

1. **A backup must pass integrity verification before it can qualify for
   retention.** An unverified artifact is quarantined for inspection, never
   counted, and never deleted by the retention job. Deleting an artifact
   whose verification failed would destroy the evidence of the failure.

2. **Never delete the only known-good backup.** At every point in the
   retention calculation, the job must confirm that at least one verified
   artifact remains in `daily/` **and** at least one remains in `weekly/`. If
   a deletion would empty either tier, the deletion is refused and the job
   exits non-zero with a clear message.

3. **Only artifacts inside the retention horizon are ever candidates.** A
   daily artifact is a candidate for deletion only when it is older than the
   7 most recent daily artifacts. A weekly artifact is a candidate only when
   it is older than the 4 most recent weekly artifacts.

4. **Delete the artifact and its sidecars together.** The `.sha256` and
   `.meta.json` files are deleted with the artifact. A manifest without its
   artifact is misleading, and an artifact without its manifest cannot be
   verified.

5. **Never delete anything that is not a backup artifact.** The deletion job
   may only touch files matching the exact backup naming pattern inside
   `daily/` and `weekly/`. It must refuse to operate on any other path, on
   the App Folder root, or on a path it does not recognise. The Dropbox probe
   file `asala-check.txt` is not a backup and must never be deleted by the
   retention job.

6. **Log every deletion.** Each deleted path is logged. The log carries paths
   and timestamps, which are not sensitive.

7. **The retention job is a separate concern from the backup job.** A backup
   that succeeds and a retention pass that fails are separate outcomes. A
   failed retention pass leaves extra artifacts in place - which costs a
   little storage - and must never be treated as a backup failure, and must
   never cause artifacts to be deleted more aggressively to "catch up".

### Data-retention obligations

> **Retention is subject to applicable data-retention obligations and must be
> reviewed by the owner before production activation.**

The 7-daily / 4-weekly policy above is a **starting point chosen for this
document**, not a legal conclusion. ASALA holds customer data: names, phone
numbers, addresses, order history and payments. The applicable obligations
have not been reviewed, and this document does not assert what they are.

Before any schedule is activated, the owner must confirm:

- Whether customer or transaction records must be retained for a minimum
  period that is **longer** than 4 weeks. If so, the weekly count and the
  overall retention window must be increased, and the cost re-checked against
  the GitHub Actions allowance and the Dropbox storage allowance.
- Whether any record category must be retained for a **shorter** period, in
  which case a single combined dump cannot satisfy it - a per-category
  retention model would be needed, which is a different design.
- Whether the backup copies themselves inherit the same obligations as the
  live data. They do: a backup contains the same personal data, so an
  encrypted backup still has to be protected, and its deletion still has to
  be governed.

**Until that review is recorded, retention is not approved for production.**

---

## 8. Restore procedure

Restoration is a **manual, out-of-band operation**. It does not happen in the
backup workflow, and it does not need the private key.

### Prerequisites

- The owner has the age **private** key (the offline file or the printed
  recovery copy).
- A **disposable** PostgreSQL target that is not production.
- `pg_restore` from a `pg_dump` version **the same as or newer** than the one
  recorded in the manifest.

**The version prerequisite is enforced, not just documented.** The restore
reads the `pg_dump` version from the manifest, asks the local `pg_restore`
for its own version with `pg_restore --version`, and refuses before it runs
the restore command when the local tool is older. The comparison is numeric
and component by component, so `18.10` is correctly newer than `18.4`.

The check is **never skipped**. If the local version cannot be obtained, or
the manifest's recorded version cannot be parsed, the restore is refused
rather than attempted on a guess - a version check that silently passes when
it cannot run is not a check.

A refusal names the two versions. A version is not a secret, and no URL,
password or key is ever included.

**The restore uses the same credential mechanism as the backup.** The
target's password is moved into a private `.pgpass` file inside the
restore's own work directory, and `pg_restore` is given a passwordless
connection string plus the path to that file. The password is never on the
command line, and the file is removed when the restore finishes. See "The
password never reaches the command line" above.

### Steps

```
# 1. Create a disposable target. Never restore over production.
createdb asala_restore_test

# 2. Fetch the artifact and its manifest from Dropbox into a clean directory.
#    (The download step is manual and owner-driven.)

# 3. Verify the ciphertext BEFORE decrypting. A corrupt download is caught here.
sha256sum -c asala-<timestamp>.age.sha256

# 4. Decrypt with the private key. The passphrase, if the key is passphrase-
#    protected, is entered interactively and never appears in a command line,
#    a script, or a shell history.
age --decrypt --identity asala-backup-key.txt \
    --output restored.dump asala-<timestamp>.age

# 5. Confirm the dump is structurally valid and complete BEFORE restoring.
pg_restore --list restored.dump

# 6. Restore into the disposable database.
pg_restore --no-owner --no-acl --dbname=asala_restore_test restored.dump

# 7. Verify (section 9). The restored database is now evidence.
```

### Rules for a restore

- **Never restore over a database that holds real data.** A restore is
  destructive by nature: it replaces the target's contents. The target must
  be disposable, and its name must be on the allow-list, exactly as the
  migration gate requires.
- **Never restore to production as a first step.** The first restore always
  goes to a disposable database and is verified there (section 9). Only after
  a restore has been proven does restoring into production become a
  considered option.
- **The private key is entered interactively.** A passphrase must never appear
  in a command line, because command lines are visible in process listings
  and can end up in shell history.
- **The decrypted dump is sensitive.** It is plaintext customer data on a
  disk. It is deleted after the drill, and it is never uploaded anywhere.

### Restoring production after a loss

This is the hardest case and it is deliberately spelled out, because
"restore the backup" is not a one-click operation:

1. Provision a **new** database (a new Neon branch, or a restored Neon
   database) and point the API at it.
2. Restore the newest **verified** artifact into it.
3. Verify it with the full drill from section 9.
4. Re-point the application at the restored database.
5. **Reconcile.** A backup is a point in time. Orders, payments, stock
   movements and audit rows created after the dump are **not** in it. If the
   database was lost, those rows are gone unless Neon-side recovery can
   retrieve them. This is the strongest argument for the backup frequency
   being as high as the cost allows.
6. Update the record of what was lost, and notify the owner.

---

## 9. Restore drill and verification requirements

A backup is only **tested** when a restore drill has succeeded. Uploading a
file is not a test. The project's own standard, from `docs/DECISIONS.md`:

> "A backup counts as tested only after an upload, an integrity check and a
> restore drill succeed."

### The drill

The drill restores a verified artifact into a **disposable** database and
verifies it at three levels. All three must pass.

#### Level 1 - schema

```sql
-- The table set must match the reviewed schema.
SELECT count(*) FROM information_schema.tables
 WHERE table_schema = 'public' AND table_type = 'BASE TABLE';

-- The migration chain must be intact and at the expected head.
SELECT version_num FROM alembic_version;

-- Every expected table must be present.
SELECT table_name FROM information_schema.tables
 WHERE table_schema = 'public' ORDER BY table_name;
```

The check compares the restored table set against the reviewed schema in
`docs/DB_SCHEMA.md` (Revision 5.2) and the expected Alembic head. A missing
table means the dump is incomplete.

#### Level 2 - row counts

Every business table's row count is compared against a **recorded baseline** -
a table of expected counts captured before the drill from the source database
or from a known-good reference. The comparison is per table, and the drill
fails if any table's count differs.

The comparison is a count comparison, not a content comparison: it proves the
right volume of data arrived, at low cost. A stronger check - comparing
checksums of the whole table - is possible and is a reasonable later
addition, but it is not required to call the drill passed.

The drill must also confirm the **protected** tables are protected in the
restored copy: the never-delete triggers and the append-only guards must
exist and be enabled after a restore. A restore that silently dropped the
triggers would be a database that loses its financial history to an
accidental `DELETE`.

#### Level 3 - application-level smoke tests

The restored database must actually work with the application, because a
schema that matches and a table count that matches do not prove the data is
usable. The smoke tests, run against a **copy** of the restored database in
a local application instance:

| Smoke test | What it proves |
|---|---|
| `/health` returns 200 | The application connects and the schema is what it expects. |
| The public product list returns the expected products | The catalogue reads correctly and images resolve. |
| A checkout can be created and confirmed in a test order | The write path, the idempotency constraint, the stock reservation and the order triggers all work on restored data. |
| A staff account can authenticate (MFA path) | The `staff_users`, `staff_mfa_credentials` and `auth_sessions` tables survived with usable data. |
| An admin list endpoint returns rows | The RBAC joins work against restored grant tables. |
| The audit log is present and protected | The append-only and retention guards are in force. |

A restored database that fails a smoke test is **not** a successful restore,
even if the schema and the counts are perfect.

### Drill frequency and record

- A drill must be run **at least once before any schedule is activated**, and
  the result recorded in this document or a dated drill report.
- After that, a drill is run **on a rotation** (the owner chooses; monthly is
  a reasonable default) and **after any change** to the schema, the backup
  pipeline, the encryption scheme, or the Dropbox configuration.
- A drill that fails invalidates the last known-good status. The affected
  backups are re-verified, and the schedule is disabled until it passes.
- A drill must be run against a **production-derived** artifact to prove the
  real pipeline works. A drill against a hand-made test archive proves only
  that `pg_restore` runs.

---

## 10. Failure handling, retries, timeouts and safe logs

### Exit codes

The backup command follows the convention already used by
`app.tracking.retention_sweep`, where the exit code is the contract with the
scheduler. The codes below are the ones the tool actually returns today
(`backend/app/backup/cli.py`).

| Code | Meaning | Operator action |
|---|---|---|
| `0` | The command ran and succeeded. | Nothing. |
| `1` | The command could not run: the database was unreachable, the dump failed, the encryption failed, the upload failed, or the **remote verification failed**. Nothing was published as a good backup. | Investigate. The backup is **not** usable. |
| `2` | The configuration was refused: the age public key was missing, the Dropbox credentials were missing, or the identity file was missing. | Fix the configuration. |
| `3` | The **restore target** was refused: it is remote, it is pooled, it is malformed, it is not in the restore allow-list, or the connected database is not the one that was configured. Nothing was written. | Fix the target. This is the fail-closed gate, and it is deliberately not a generic failure. |

**Exit code `3` is the restore's bad-target code.** It is the same refusal the
backup's source guard performs, applied to the database a restore *writes* to.
A restore that was refused with `3` touched nothing: the target was refused
before a connection was opened, before anything was decrypted and before
`pg_restore` was run.

The allow-lists a restore is given are resolved in this order:

1. `ASALA_BACKUP_RESTORE_ALLOWED_DATABASE` and
   `ASALA_BACKUP_RESTORE_ALLOWED_HOSTS`, when they are set;
2. otherwise `ASALA_BACKUP_ALLOWED_DATABASE` and
   `ASALA_BACKUP_ALLOWED_HOSTS`.

The fallback is to the **backup** lists only. It is never to
`ASALA_DATABASE_URL` - that URL points at production - and it is never an
implicit "allow everything". An empty list refuses every target.

The distinction between `1` and `2` matters too: a refused configuration is
an operator problem that must be fixed before anything can work, while a
failed run is a real failure of the job itself.

### Retries

| Stage | Retries | Policy |
|---|---|---|
| `pg_dump` | 0 | A dump failure is a real failure. Retrying a dump against production adds load for no benefit. Fix the cause. |
| `age` encryption | 0 | Local computation. A failure is a bug or a missing key. |
| Dropbox upload | 2 | Transient network errors are common. Retry with backoff. **A retry must not create a second artifact**: the upload uses `mode: overwrite` on the same timestamped path, so a retry replaces rather than duplicates. |
| Remote verification | 1 | A failure here is a real integrity failure, not a network blip, but one re-download is reasonable to distinguish the two. |
| Retention | 0 | Deliberate. See below. |

**The retention pass does not retry.** A deletion is destructive, and a retry
loop over deletions is how a backup system destroys its own backups. If the
retention pass fails, it fails, the artifacts stay, and a human looks.

### Timeouts

The workflow needs an explicit `timeout-minutes`, and so does every network
call inside it:

- The whole job: a generous timeout, because a `pg_dump` of a growing
  production database gets slower over time. The value must be set with
  headroom, and reviewed as the database grows.
- `pg_dump`: an explicit timeout so a hung connection cannot consume the
  whole job budget.
- `curl` (Dropbox calls): `--connect-timeout` and `--max-time` on every call,
  so a hung Dropbox connection fails fast rather than burning the job
  timeout.
- `age`: no timeout needed; it is local computation.

### Safe logging

The rule is the one the rest of the project already follows: **the log says
what happened, never what was secret.**

| May be logged | Must never be logged |
|---|---|
| The dump timestamp and artifact name | The database URL |
| The source host and database name | The database password |
| The dump and artifact sizes | The age private key or its passphrase |
| The SHA-256 of the encrypted artifact | The age public key is *safe*, but it is not needed in the log either |
| The `pg_dump` version | The Dropbox access token or refresh token |
| The upload path and the verification result | Any row, customer name, phone number, address or order number |
| The exit code and the failure reason | The plaintext dump, in whole or in part |

The Dropbox access token must be masked with `::add-mask::`, exactly as
`dropbox-check.yml` already does, immediately after it is obtained.

The age **private** key is not on the runner and must never be introduced
onto it, so no masking is needed for it - and introducing it "temporarily"
would defeat the entire design.

---

## 11. GitHub Actions: permissions, concurrency, secrets, dispatch and activation

### The workflow file

**Not created yet.** The planned file is `.github/workflows/backup.yml`.

**Phase 1 implemented the command the workflow would call, not the workflow
itself.** `python -m app.backup.cli backup` is the entry point, and it is
tested locally. The workflow, the schedule and the secrets that would feed
it are all still to be built, and nothing in the repository can run on a
timer today.

It follows the shape of `tracking-retention-sweep.yml`, which is the
project's proven template for a production workflow.

### Permissions

```yaml
permissions:
  contents: read
```

The job only needs to read the repository. It does not write to it, does not
create releases, and does not publish artifacts.

### Concurrency

```yaml
concurrency:
  group: backup
  cancel-in-progress: false
```

`cancel-in-progress: false` is important and is the same reasoning as the
sweep: **cancelling a half-finished backup would be worse than letting it
finish.** A cancelled run could leave a partial dump, or an uploaded but
unverified artifact. Letting it finish produces a clean outcome or a clean
failure.

The `concurrency` key also prevents two backups overlapping, so a slow backup
cannot stack on the next scheduled one.

### Secrets

| Secret | Status | Purpose |
|---|---|---|
| `ASALA_DATABASE_URL` | **Does not exist yet.** | The production database URL. Required. |
| `ASALA_BACKUP_AGE_RECIPIENT` | **Does not exist yet.** | The age **public** recipient key. Required. |
| `DROPBOX_APP_KEY` | **Exists.** | Dropbox OAuth. |
| `DROPBOX_APP_SECRET` | **Exists.** | Dropbox OAuth. |
| `DROPBOX_REFRESH_TOKEN` | **Exists.** | Dropbox OAuth. |

The three Dropbox secrets already exist and are not modified by this work.

**The age private key is not, and will never be, a repository secret.** It is
the one secret that stays offline. The workflow encrypts; it never decrypts.

### Repository variables

| Variable | Status | Purpose |
|---|---|---|
| `ALLOW_PRODUCTION` | **Does not exist yet.** | The production gate, same value (`yes`) and same exact-match comparison as the retention sweep. |

**No repository variable exists today.** The `gh variable list` output is
empty, and `ALLOW_PRODUCTION` is not set, so the production path is closed.

### Manual dispatch

```yaml
on:
  workflow_dispatch:
    inputs:
      database_url:    # for a disposable-database test run
      dry_run:         # report what would happen, change nothing
```

A manual run with a `database_url` input tests the whole pipeline against a
disposable database and **never touches the secret**. A manual run with no
input uses the repository secret, and that path is refused unless
`ALLOW_PRODUCTION=yes`.

This gives the owner the **manual backup before an important production
change** that the schedule decision requires. It is also how the first real
end-to-end test will be run.

### The safety gate

The backup job is a **different code path** from the migration guard, and the
migration guard does not cover it. The backup needs its own gate, modelled on
`backend/migrations/guard.py`:

- The target database must be named exactly in an allow-list variable.
- A production target needs a **target-bound** authorization naming exactly
  that host and database - not a non-empty flag.
- A pooled (`-pooler`) host is always refused, because a pooled session
  cannot be bound to a database.
- The live `current_database()` is verified against the expected name.
- Refusal messages never contain a URL, a password or a secret.

The backup reads the database, so it is less dangerous than a migration - but
it reads **production customer data**, and a misdirected backup is a data
exfiltration event. The gate is therefore not optional.

### The backup target boundary

This section states precisely what the safety gate does and does not
guarantee, because a control that is described as stronger than it is will
be relied on when it cannot carry that weight.

**The boundary is a pair of controls**, and a backup or restore may only
proceed when **both** hold:

| # | Control | What it is |
|---|---|---|
| 1 | **The allow-lists** (`ASALA_BACKUP_ALLOWED_HOSTS`, `ASALA_BACKUP_ALLOWED_DATABASE`, and the `ASALA_BACKUP_RESTORE_*` equivalents) | The **operator intent** control. Every host and database must be named explicitly. An empty allow-list refuses everything. |
| 2 | **The connected identity check** (`verify_connected_database`) | The **technical** control. After connecting, the live `current_database()` must equal the configured database name. |

**The pooled-host check is a third, redundant layer — a pre-filter on a
name.** It refuses a host whose *name* contains `pooler`, because a pooled
session is not bound to one database and so `current_database()` cannot
prove which database was read. It is defence in depth and a convenient
early refusal for one common naming convention.

It is **not** part of the boundary, and this document does not claim it is.
Concretely:

- A pooled host that is **not** on the allow-list is refused — by the
  allow-list, not by the name check.
- A pooled host that **is** on the allow-list was admitted by a deliberate
  operator decision. The name check refuses it anyway, which is the
  defence-in-depth property, and it is deliberately kept.
- A host called `pgbouncer.internal` or `pool.prod.internal` does **not**
  contain the substring `pooler`, so the name check does not fire. Such a
  host is still refused unless it is on the allow-list.

The helper is named `_looks_like_a_pooled_host_name` for exactly this
reason: the name says what it does, so that nobody later "simplifies" it
into a real control, or removes it believing it is load-bearing.

**The residual limitation, stated plainly.** For an allow-listed host, the
identity check is the only remaining guarantee. On a pooler in
transaction-pooling mode, `current_database()` returns the name of whatever
database the pooled backend happens to be serving — which may match the
expected name and still not prove which database the dump actually came
from. The name check cannot fix this either; it only happens to catch two
of the possible names.

**No technical pooler detection is attempted**, deliberately. There is no
reliable, portable way for a client to ask libpq "am I behind a pooler?" —
PgBouncer does not advertise itself, and `SHOW POOLS` requires pooler
credentials. A half-working detection would create a false sense of
assurance, which is worse than an honest pre-filter.

**What is not claimed:** this is not an exploitable gap in the current code.
It requires an operator to explicitly allow-list a pooled host that they
believe to be a local development proxy — a configuration mistake, caught by
a defence-in-depth layer, in a tool whose whole design is that the operator
must explicitly authorise every host.

### Schedule activation gates

**No schedule exists. No `schedule:` block will be added until the owner
approves it.** The gates, all of which must be closed first:

- [ ] The age keypair is generated by the owner, and the private key is stored
      offline with a printed recovery copy. The round-trip check passes.
- [ ] `ASALA_BACKUP_AGE_RECIPIENT` is set as a repository secret.
- [ ] The backup command is implemented and passes its tests.
- [ ] The backup workflow file exists, is reviewed, and has **no active**
      `schedule:` block.
- [ ] `ASALA_DATABASE_URL` is set as a repository secret, and
      `ALLOW_PRODUCTION` is set to `yes` - deliberately, visibly, as the
      second step.
- [ ] The full pipeline has been run against a **disposable** database
      successfully: dump, encrypt, upload, download, verify.
- [ ] A **restore drill** has passed all three levels (section 9) against a
      production-derived artifact.
- [ ] The data-retention obligation review (section 7) is recorded.
- [ ] The cost has been accepted (section 12).
- [ ] The owner has decided how they will be told when a backup fails
      (section 10).
- [ ] Only then is the `schedule:` block added, in a **separate, explicit
      change** - the same way the tracking sweep's schedule is handled.

---

## 12. Cost and GitHub Actions usage

**The earlier 30-minute schedule decision does not carry over to this job.**
That decision was computed for the *tracking retention sweep*: a command that
takes about 2.3 seconds and deletes aged rows from one log table. A backup
job is a different animal - it dumps a growing production database, compresses
and encrypts it, uploads it over the network, and downloads it back to verify.

### The measured facts, from the same GitHub billing documentation used for
`docs/TRACKING_RETENTION_OPERATIONS.md`

| Fact | Value |
|---|---|
| The repository | **Private**, on the **GitHub Free** plan |
| Included compute | **$12 per month** |
| Linux 2-core (`ubuntu-latest`) rate | **$0.006 per minute** |
| What that buys | 2,000 Linux minutes |
| Rounding | Each **job** is rounded up to the nearest whole minute |
| No payment method | Usage is **blocked** once the included compute is spent |

### The cost of a daily backup

A daily job is cheap on minutes and potentially expensive on **storage**.

| Frequency | Runs/month | Billable minutes | Cost/month |
|---|---|---|---|
| **Once daily** | 30 | 30 | **$0.18** |
| Every 6 hours | 120 | 120 | $0.72 |
| Every 30 minutes | 1,440 | 1,440 | $8.64 |

A daily schedule costs **$0.18/month** against a $12 allowance - about 1.5%
of the included compute. **The compute cost is not the constraint.** The
constraint is:

- **The job duration.** GitHub bills a whole minute per job however long it
  takes, but the *job timeout* is what bites. A `pg_dump` of a large
  production database, plus encryption, plus an upload and a download-back
  verification, is not a 10-second job. The timeout must be set with real
  headroom, and a job that hits its timeout is a **failed backup** that still
  costs a minute.
- **The retention window.** The compute cost of the daily schedule is
  negligible; the *storage* cost is 11 artifacts, each the size of a
  compressed dump. The size depends on production data volume, which is
  currently near zero (the production tables are empty - see
  `docs/INCIDENT_0004_RBAC_PRODUCTION.md`) and will grow with orders. The
  owner must re-check Dropbox's storage allowance against the expected
  production volume.
- **The included-compute risk.** Even at $0.18/month, if the allowance is
  exhausted by *other* workflows, the runs are **blocked** - and a blocked
  backup is a silent absence of backups. This is the same failure mode
  `docs/TRACKING_RETENTION_OPERATIONS.md` warns about, and it is why the
  notification requirement in section 10 is not optional.

### The $0 rule

`docs/DECISIONS.md` states: "Budget is 0. No paid service or payment method
without explicit owner approval."

A daily GitHub Actions schedule fits the included allowance, so it does not
breach the $0 rule. **Adding a payment method to the GitHub account would
breach it** and is not proposed here. The consequence - that runs are blocked
when the allowance is spent - must be monitored instead.

---

## 13. Production safety requirements and owner approval gates

### Standing rules, inherited from the project

These come from `docs/INCIDENT_0004_RBAC_PRODUCTION.md` and
`docs/MIGRATIONS.md` and are not relaxed by this document:

1. **No Owner may be designated against production.**
2. **No production seeding, no production testing, no production deploy**
   until the owner says so.
3. **No further migration may be run against production** without the
   owner's explicit approval.
4. The local `ASALA_MIGRATION_DATABASE_URL` points at production. Change it
   to a local or scratch database before running any Alembic command.
   **This is still live.**

### Rules specific to backups

5. **The backup job is a production read and needs its own fail-closed
   gate.** Adding the database URL to the repository secret store is not
   enough: a production run needs the exact database allow-listed, a
   target-bound authorization, and `ALLOW_PRODUCTION=yes`.
6. **A backup never modifies the database.** `pg_dump` only reads. The job
   must use a role with no DDL and no DML rights.
7. **The `asala_backup` role does not exist yet.** `docs/DB_SCHEMA.md`
   section 13 describes it as read-only and "for the backup job", but no
   migration creates it. Until it exists, a backup would run with whatever
   credentials the URL carries - which today would be the application's own
   role, or worse, the migration role. **Creating that role is a separate
   decision with its own migration, and is outside this document.** Until it
   is resolved, the owner must be told that the backup job runs with
   over-privileged credentials.
8. **The private age key never enters any automated system.** Not GitHub, not
   Dropbox, not the repository, not a log, not a build artifact.
9. **No backup is activated before a restore drill has passed.**

### Approval gates, in order

The owner approves these as separate decisions. Bundling them is how the
`0004_rbac` incident happened.

| # | Gate | State |
|---|---|---|
| 1 | The encryption scheme and key custody (age, offline private key) | **Approved for the specification.** Key not yet generated. |
| 2 | The retention policy (7 daily, 4 weekly, 11 artifacts) | **Approved for the specification.** The data-retention obligation review is still outstanding. |
| 3 | The daily schedule frequency | **Approved in principle.** Not activated. |
| 4 | The backup command implementation and its tests | **Done for the LOCAL-ONLY Phase 1.** 46 tests pass. The command refuses every remote target, so it cannot yet run against production. |
| 5 | The workflow file, with no active schedule | **Not started.** |
| 6 | The `asala_backup` role decision | **Not started.** |
| 7 | The data-retention obligation review | **Not started.** |
| 8 | The cost acceptance | **Not started.** |
| 9 | The first restore drill | **Done LOCALLY only.** A real drill against a local disposable database passes. The **production** restore drill has not been performed and cannot be until the production target is deliberately enabled. |
| 10 | The schedule activation | **Not started.** |

---

## 14. Incident response and recovery

### 14.1 A backup run failed

**Detection:** the workflow run is red, or the notification fires.

**Response:**

1. Read the log. The exit code says which stage failed.
2. **Confirm the previous backup is still good.** The failed run does not
   affect earlier artifacts, but this must be *checked*, not assumed - list
   the Dropbox folder and confirm the newest verified artifact and its
   timestamp.
3. Fix the cause. A `pg_dump` failure usually means the database was
   unreachable or the dump was too large for the timeout; a `2` exit means a
   configuration error (a missing key, a missing secret, an unauthorized
   target); a verification failure means the artifact is corrupt and the
   cause must be understood before the next run.
4. Run a **manual** backup once the cause is fixed. This is exactly what the
   manual dispatch path is for.
5. If two or more consecutive runs fail, the backup coverage is at risk and
   the owner must be told directly, not only through the Actions tab.

**Do not** delete anything during an incident. Deleting artifacts while
investigating a failure can destroy the evidence.

### 14.2 The database is lost or corrupt

This is the scenario the whole system exists for.

**Immediate:**

1. **Stop the writes.** Put the application into a state where it is not
   writing to a lost database. Do not let it create a new, empty, incomplete
   database that looks like a restore.
2. **Preserve Neon-side evidence.** Do not delete the Neon branch, database
   or any Neon-side recovery point. Neon-side point-in-time recovery is a
   separate recovery path and it is destroyed by the first careless write.
3. Establish how far back the loss goes, and whether Neon-side recovery can
   cover the gap.

**Restore:**

4. Identify the newest **verified** artifact in `daily/` or `weekly/`, and
   its timestamp. The timestamp is the moment the data was captured, and
   **everything after it is not in that backup.**
5. Provision a fresh database and restore into it (section 8).
6. Verify it with the full drill (section 9). **A restore that is not
   verified is not a restore.**
7. Re-point the application, then reconcile any gap.

**Reconciliation** is the part that cannot be skipped. A backup is a point
in time. Orders, payments, stock movements, loyalty events and audit rows
created after the dump are not in it. If Neon-side recovery cannot retrieve
them, they are gone, and the owner must be told what is missing and what
that means for orders that customers believe were placed.

**If no verified artifact exists** - which is the situation today, because
there is no backup system at all - then there is no restore path, and the
incident is a total loss of the database. This is the risk this document
exists to close.

### 14.3 The age private key is lost

**Every existing backup is permanently unreadable.** There is no escrow and no
second copy in any automated system, by design.

**Response:**

1. Determine whether the printed recovery copy exists and is legible.
2. If it does: re-construct the private key file from the printed copy, and
   verify it against an existing artifact by decrypting it and checking the
   SHA-256 of the plaintext against a known-good manifest.
3. If it does **not**: the backups are gone, and the database must be
   recovered from Neon or from scratch. There is no third option.

**Prevention:** the printed recovery copy is a requirement, and its existence
should be confirmed by the owner at the point the keypair is created. A
backup whose key is lost is not a backup.

### 14.4 The Dropbox account or credentials are compromised

**Response:**

1. **Rotate the Dropbox credentials** in the Dropbox App Console, then update
   the three repository secrets.
2. **Assume the artifacts are exposed.** They are encrypted with age, so the
   *content* is not readable without the private key - that is the entire
   point of the design. The filenames, sizes and timestamps are still
   visible.
3. Because the private key is offline, the exposure is bounded: an attacker
   with the Dropbox tokens has ciphertext and nothing else.
4. If the private key was *also* compromised, the backups are fully exposed.
   That is the scenario the offline custody exists to prevent, and it is why
   the key must never have been in any system that could be compromised.
5. Review what is in the folder and delete anything unexpected.

### 14.5 A backup artifact fails its integrity check

**Response:**

1. **Do not delete it.** It is the evidence.
2. Move it to a `quarantine/` folder in the App Folder - a folder the
   retention job never touches and never deletes from.
3. Do not count it toward retention. An unverified artifact does not qualify.
4. Investigate: was the upload truncated, was the download corrupted, was the
   encryption wrong, was the disk full?
5. If the most recent artifact fails verification, the previous one becomes
   the newest known-good backup - and the coverage window widens. Tell the
   owner, because the coverage window is the thing that matters.

---

## 15. Where this work will live

The table below separates what exists from what is still to be built.

| File | What it holds | Status |
|---|---|---|
| `docs/BACKUP_OPERATIONS.md` | This document | **Created** |
| `backend/app/backup/__init__.py` | The package | **Created** |
| `backend/app/backup/guard.py` | The fail-closed target gate, modelled on `backend/migrations/guard.py` but separate from it | **Created** |
| `backend/app/backup/tools.py` | Where `pg_dump`, `pg_restore` and `age` live, and the refusal when one is missing | **Created** |
| `backend/app/backup/pgconn.py` | How a connection reaches `pg_dump`/`pg_restore` with no password in the argument vector: the `.pgpass` file, libpq's escaping rules, and the private credential file | **Created** |
| `backend/app/backup/crypto.py` | age encryption and decryption, including the post-quantum plugin identity | **Created** |
| `backend/app/backup/securetemp.py` | Private temporary directories and files: `0o700`/`0o600` on Unix, a reduced DACL on Windows | **Created** |
| `backend/app/backup/manifest.py` | The artifact name, the SHA-256 sidecar and the metadata manifest | **Created** |
| `backend/app/backup/pgversion.py` | Parsing the `pg_dump` / `pg_restore` versions and refusing an incompatible pair | **Created** |
| `backend/app/backup/pipeline.py` | The dump, encrypt, verify and restore pipeline | **Created** |
| `backend/app/backup/cli.py` | The `backup`, `verify` and `restore` commands and the exit codes | **Created** |
| `backend/tests/test_backup_guard.py` | The guard tests. No database is opened. | **Created** |
| `backend/tests/test_backup_pipeline_pg.py` | The real drill: dump, encrypt, verify, decrypt, restore, compare | **Created** |
| `backend/tests/test_backup_cli_pg.py` | The command-line exit codes and the safe output | **Created** |
| `backend/tests/test_backup_restore_guard_pg.py` | The restore target gate: an unsafe target is refused before any write | **Created** |
| `backend/tests/test_backup_secure_temp.py` | The private temporary material and the identity-conversion lifecycle | **Created** |
| `backend/tests/test_backup_pgconn.py` | The credential file: the password never in the argument vector or the environment, libpq's escaping rules, the private permissions, and the cleanup on every exit path | **Created** |
| `backend/tests/test_backup_pipeline_argv.py` | The pipeline's own command lines: no password in any argument vector, `PGPASSFILE` supplied, the inherited environment preserved, and no credential file surviving | **Created** |
| `backend/tests/test_backup_artifact_integrity.py` | The authoritative checksum sidecar and the enforced manifest fields | **Created** |
| `backend/tests/test_backup_pg_version_and_names.py` | The `pg_dump` / `pg_restore` version compatibility rule and the artifact naming contract | **Created** |
| `backend/app/backup/retention.py` | The daily/weekly promotion and the safe deletion rules | **Not created** |
| `backend/app/backup/upload.py` | The Dropbox upload and the remote verification | **Not created** |
| `.github/workflows/backup.yml` | The workflow, schedule commented out | **Not created** |

### Existing files this work uses, not modifies

| File | What is used |
|---|---|
| `.github/workflows/dropbox-check.yml` | The Dropbox OAuth flow, the upload/download/checksum pattern, the secret names. |
| `.github/workflows/tracking-retention-sweep.yml` | The workflow shape: `permissions: contents: read`, `concurrency` with `cancel-in-progress: false`, the `ALLOW_PRODUCTION` gate, the schedule-commented-out convention. |
| `backend/migrations/guard.py` | The model for the fail-closed, target-bound authorization gate. **Not modified and not imported** by the backup module. |
| `backend/app/db.py` | `redact()` for safe logs. |
| `backend/app/tracking/retention_sweep.py` | The exit-code convention the backup command follows. |
| `.gitignore` | `backups/`, `restore-test/`, `*.dump`, `*.dump.*` and `*.age` already keep plaintext dumps and encrypted artifacts out of the repository. |

---

## 16. The Phase 1 commands (IMPLEMENTED)

These commands exist today. They are **LOCAL-ONLY**: the guard refuses every
remote database.

### Required local tools

| Tool | Version used | Where it is looked for |
|---|---|---|
| `pg_dump` | PostgreSQL 18.4 | The configured path, then the standard Windows install root (`C:\Program Files\PostgreSQL\<version>\bin`), then `PATH`. The newest version wins unless a version pin is set. |
| `pg_restore` | PostgreSQL 18.4 | The same. |
| `age` | v1.4.0 | `PATH`, then `ASALA_BACKUP_AGE_BIN`. |

`ASALA_BACKUP_PG_DUMP_BIN`, `ASALA_BACKUP_PG_RESTORE_BIN` and
`ASALA_BACKUP_AGE_BIN` override the lookup with an absolute path. A missing
program is a **refusal** with exit code `2`, never a warning.

#### Pinning the PostgreSQL client version

A machine can have several PostgreSQL clients installed side by side, and
**the newest one is not necessarily the one that matches your server.** The
tool always selected the newest, which is right often enough to look
correct and is wrong exactly when it matters - a machine with 16 and 18
installed, backing up a 16 server, silently gets the 18 client.

`ASALA_BACKUP_PG_CLIENT_VERSION` pins it:

```
ASALA_BACKUP_PG_CLIENT_VERSION=16
```

| Rule | Behaviour |
|---|---|
| **Unset** (the default) | The newest installed client is used. This is unchanged behaviour, and every existing install keeps working. |
| **Set to a major version** | Only that release line is considered. `PostgreSQL\16` and `PostgreSQL\16.2` both satisfy a pin of `16`. |
| **The pinned version is not installed** | A **refusal**. There is no fallback to a different version and no fallback to `PATH`. |
| **A path is also configured** | The **path wins**. The pin changes the fallback order; it never overrides a deliberate choice. |
| **The pin cannot be parsed** | A **refusal**. An unparseable pin is not treated as "no pin". |

**The pin applies to `pg_dump` and `pg_restore` together.** A backup taken
with `pg_dump` 16 and restored with `pg_restore` 18 would pass the
version-compatibility check (18 is newer than 16) and would still surprise
the operator, so pinning both removes that whole class of problem.

**The comparison is numeric.** `18.10` is newer than `18.4`, because the
comparison is component by component rather than textual. A directory that
is not a version at all - `PostgreSQL\dev` - is skipped rather than
crashing the scan.

**On Linux and macOS** there is no version directory to scan, because the
client comes from `PATH` or the package manager. A pin there is honoured
**only** if the resolved client actually reports that version; if it does
not, the pin is a refusal rather than a warning. This is deliberate - a pin
that cannot be verified must never become a silent no-op.

**A note on age v1.4.0 and post-quantum keys.** This age build generates a
**post-quantum** keypair by default. The native public key is a long
`age1pq1...` string, and the native private key is an `AGE-SECRET-KEY-PQ-...`
line that `age -d` does not accept. The private key must first be converted:

```
age-plugin-pq -identity -o plugin.key identity.txt
```

The resulting `AGE-PLUGIN-PQ-1...` identity is what `age -d -i` uses. The
module does this conversion itself, so the operator does not have to. The
converted identity is written into a **private temporary directory** that
only the running user can enter, and it is removed on every exit path -
success, failure, and an exception raised by the caller - so the private key
never survives the operation that needed it.

**Python dependencies: none.** The backup module uses only the standard
library plus SQLAlchemy and psycopg, which the application already has. There
is no `age` Python package, and no new entry in `requirements.txt`.

### The configuration

Every variable is documented in `backend/.env.example` with an empty value.

| Variable | Meaning |
|---|---|
| `ASALA_BACKUP_DATABASE_URL` | The database to read. **Never** taken from `ASALA_DATABASE_URL`. |
| `ASALA_BACKUP_ALLOWED_DATABASE` | The exact database name that may be read. |
| `ASALA_BACKUP_ALLOWED_HOSTS` | The exact local hosts that may be read. |
| `ASALA_BACKUP_RESTORE_ALLOWED_DATABASE` | The exact database name a **restore** may write to. Empty falls back to `ASALA_BACKUP_ALLOWED_DATABASE`. |
| `ASALA_BACKUP_RESTORE_ALLOWED_HOSTS` | The exact local hosts a **restore** may write to. Empty falls back to `ASALA_BACKUP_ALLOWED_HOSTS`. |
| `ASALA_BACKUP_AGE_RECIPIENT` | The age **public** recipient key. |
| `ASALA_BACKUP_PG_DUMP_BIN` | Optional absolute path to `pg_dump`. |
| `ASALA_BACKUP_PG_RESTORE_BIN` | Optional absolute path to `pg_restore`. |
| `ASALA_BACKUP_AGE_BIN` | Optional absolute path to `age`. |
| `ASALA_BACKUP_PG_CLIENT_VERSION` | Optional PostgreSQL client **major** version to pin, e.g. `16`. Empty means the newest installed client wins. A pinned version that is not installed is a refusal, never a fallback. |

### The restore target is gated too

A restore **writes** to its target, so restoring into the wrong database
destroys the wrong database. The restore target therefore passes the same
fail-closed gate as a backup source, and it is checked in this order:

1. **the target gate** - a pure string check. The host must be on the local
   allow-list, the database name must be on the allow-list, and a remote,
   Neon-shaped or pooled host is refused even when it is listed. No
   connection is opened and nothing is read from disk, so an unsafe target
   is refused before the tool touches the artifact at all;
2. **the artifact verification** - a corrupt artifact is caught before
   anything is decrypted;
3. **the connected database's identity** - the live `current_database()` must
   equal the database the URL names, and the target must be empty. Both need a
   connection and both run before the restore command is run.

A refused target exits with code `3` (`bad_target`), the same as any other
unusable target. No refusal message carries a URL, a username or a password.

### The commands

```
# Create a backup. The artifact, its checksum and its manifest land in the
# output directory.
python -m app.backup.cli backup --output-dir <dir>

# Verify an artifact against its checksum and manifest.
python -m app.backup.cli verify --artifact <dir>/asala-<timestamp>.dump.age

# Restore an artifact into an EMPTY, disposable database.
python -m app.backup.cli restore \
    --artifact <dir>/asala-<timestamp>.dump.age \
    --target-url postgresql://<user>:<pass>@127.0.0.1:5432/<disposable_db> \
    --identity <path-to-plugin.key>
```

The `restore` command needs the **plugin** identity, not the native one. See
the note above.

### The exit codes

| Code | Meaning |
|---|---|
| `0` | The command ran and succeeded. |
| `1` | The target was refused, a tool failed, or the dump, encryption or restore failed. |
| `2` | The configuration was refused: a missing variable, a missing recipient, or a missing tool. |
| `3` | The restore target was not usable: it already holds tables, or it could not be reached. |

### What the commands produce

```
status=ok artifact=asala-2026-12-15T091423Z.age dump_bytes=250221 artifact_bytes=251928 source=127.0.0.1/asala_backup_test
status=ok artifact=asala-2026-12-15T091423Z.age sha256=42e34750ceb45004bb92f433005e9eb51bfe11f06ce74168ab96eefcd5a5346af
status=ok restored_tables=67 restored_rows=60
```

No line carries a URL, a password, a key or a customer detail.

### The artifact

Three files, with deterministic names:

```
asala-2026-12-15T091423Z.age            the encrypted dump
asala-2026-12-15T091423Z.age.sha256     the SHA-256 of the encrypted artifact
asala-2026-12-15T091423Z.age.meta.json  the metadata manifest
```

---

## 17. Unresolved questions for the owner

1. **Data-retention obligations.** What minimum retention period applies to
   ASALA's customer and transaction records? If it exceeds 4 weeks, the
   weekly count must rise, and the cost must be re-checked. Section 7 is
   marked as requiring this review.
2. **The `asala_backup` role.** It is described but does not exist. Creating
   it needs a migration - which, per the incident rules, needs its own
   approval and a scratch-branch test first. Until then the backup job runs
   with over-privileged credentials.
3. **Backup frequency.** Daily is approved in principle, but the cost
   analysis depends on the dump duration, which depends on the production
   data volume, which is currently near zero. The frequency should be
   revisited once real order volume exists.
4. **Neon-side protection.** Does the Neon plan include branching or
   point-in-time recovery? This was not verified, because the audit was not
   permitted to connect to Neon. It does not change the need for an
   off-platform encrypted copy, but it changes how much a *local* disaster
   costs.
5. **Notification channel.** The owner needs to say how they will be told
   when a backup fails - a GitHub notification on a watched workflow, an
   external uptime monitor, or something else. No workflow in the repository
   configures a notification today.
6. **The age key's passphrase.** Whether the private key should also carry a
   passphrase, and where that passphrase is stored. A passphrase adds a second
   thing to lose.

---

## 18. Related documents

- `docs/TRACKING_RETENTION_OPERATIONS.md` - the operations document this one
  follows in structure and in discipline. It documents the tracking cleanup,
  not the backup, and its schedule is also commented out.
- `docs/DECISIONS.md` - the confirmed decisions, including the backup policy
  that this document specifies.
- `docs/MVP_SCOPE.md` - the safety rules, including the line that records the
  backup job as not built.
- `docs/MIGRATIONS.md` - the migration safety gate and the roles that do not
  yet exist.
- `docs/INCIDENT_0004_RBAC_PRODUCTION.md` - the incident that produced the
  fail-closed gate, and the standing production rules.
- `docs/DB_SCHEMA.md` - the reviewed schema, including the `asala_backup`
  role that does not exist yet.
