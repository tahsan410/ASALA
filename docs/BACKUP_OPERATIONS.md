# Backup Operations

How ASALA's PostgreSQL database will be dumped, encrypted, uploaded to Dropbox,
verified, retained and restored - and what must be true before any of it runs
against production.

> **Status: SPECIFICATION ONLY. NOTHING IS IMPLEMENTED.**
>
> **No production backup currently exists.** There is no backup command, no
> backup workflow, no encryption step, no upload of any database, and no
> restore drill. Production data has **zero** copies outside Neon.
>
> **The existing Dropbox connectivity probe is not a database backup.**
> `.github/workflows/dropbox-check.yml` uploads a three-line text file
> (`asala-check.txt`), compares its SHA-256 and deletes it. It never connects
> to a database and never moves a row. It proves that the Dropbox App Folder
> credentials work. It proves nothing about backups.
>
> **Backup and restore have not been tested.** Nothing in this document may be
> read as a claim that a backup has ever been created, uploaded, verified or
> restored. This document describes what will be built and how it will be
> proven.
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
| `pg_dump` / `pg_restore` invocation | **Not implemented** | No file in the repository invokes either. |
| Backup command or module | **Not implemented** | There is no `backend/app/backup/`. |
| Encryption (age or otherwise) | **Not implemented** | No key generation, no encryption step. |
| Dropbox upload of a database | **Not implemented** | Only the text-file probe exists. |
| Manifest / checksum of a dump | **Not implemented** | The probe compares checksums of its own text file, not of a dump. |
| Restore procedure | **Not implemented** | `.gitignore` reserves `restore-test/`, a directory that has never existed. |
| Restore drill | **Not implemented** | No drill has been run. |
| Backup workflow | **Not implemented** | No workflow dumps a database. |
| Schedule | **Not activated** | The only `schedule:` in the repository is the commented-out tracking sweep. |
| Failure notification | **Not implemented** | No workflow in the repository configures a notification channel. |
| Backup retention | **Not implemented** | Every `retention` reference in the repository is about *tracking and audit data*, not backups. |
| `asala_backup` database role | **Not implemented** | Described in `docs/DB_SCHEMA.md` section 13 and `docs/MIGRATIONS.md` section 9, but no migration creates it. `docs/MIGRATIONS.md` states plainly: "Roles and grants are not created." |
| Dropbox connectivity | **Implemented and proven once** | `dropbox-check.yml` ran manually on 2026-11-13 and succeeded. The three Dropbox secrets exist. |

**What exists that is reusable.** Three things are real and should be reused
rather than reinvented:

1. `.github/workflows/dropbox-check.yml` already contains a working Dropbox
   OAuth refresh-token exchange, an upload, a download, a checksum comparison
   and a delete, against the App Folder root. The backup workflow will use the
   same token flow and the same secret names.
2. `backend/migrations/guard.py` is the project's proven model for a
   fail-closed, target-bound authorization gate. The backup job must have an
   equivalent, because it is a different code path and the migration guard
   does not cover it.
3. `app.db.redact()` removes the database URL and password from any text
   before it is printed. The backup command must use it for the same reason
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
   asala-<timestamp>.dump.age      (encrypted)
        |
        |  sha256sum
        v
   asala-<timestamp>.dump.age.sha256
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

### Stage 2 - encryption

The dump is encrypted with **age** before it leaves the runner. See section 4.

```
age --encrypt --recipient age1... --output asala-<timestamp>.dump.age asala-<timestamp>.dump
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
<64 hex chars>  asala-2026-12-20T031500Z.dump.age
```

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
│   ├── asala-2026-12-20T031500Z.dump.age
│   └── asala-2026-12-20T031500Z.dump.age.sha256
└── weekly/
    ├── asala-2026-12-20T031500Z.dump.age
    └── asala-2026-12-20T031500Z.dump.age.sha256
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
asala-<UTC timestamp>.dump.age
asala-<UTC timestamp>.dump.age.sha256
```

The timestamp is **UTC**, in `YYYY-MM-DDTHHMMSSZ` form, and it is the moment
the dump was taken - not the moment it was uploaded. The format is
sortable lexically, so the newest artifact in a folder is simply the last one
by name, and no timestamp parsing is needed to find it.

The `.dump.age` suffix is deliberate and has a second job: `.gitignore`
already carries the pattern `*.age` alongside `*.dump` and `*.dump.*`, so an
encrypted artifact is ignored even if it is written inside the working tree by
mistake. (Verified: `git check-ignore` matches `*.age` for a
`asala-....dump.age` name.) The plaintext `.dump` is covered by `*.dump`.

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
| `pg_dump_version` | The `pg_dump` client version | A dump can only be restored by the same or a newer `pg_dump`; this is the check that prevents a version mismatch at restore time |
| `dump_format` | `custom` | Asserted at restore |
| `dump_size_bytes` | Size of the plaintext dump | Growth signal |
| `artifact_size_bytes` | Size of the encrypted artifact | The storage cost |
| `artifact_sha256` | The hash of the encrypted artifact | Duplicated from the sidecar so a single file is self-describing |
| `age_recipient` | The **public** recipient key used | Confirms which key a restore needs |
| `dump_completed` | `true` only if `pg_dump` exited 0 | A truncated dump must never look complete |
| `upload_verified` | `true` only after the round-trip check passed | The "this is a real backup" flag |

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

### Steps

```
# 1. Create a disposable target. Never restore over production.
createdb asala_restore_test

# 2. Fetch the artifact and its manifest from Dropbox into a clean directory.
#    (The download step is manual and owner-driven.)

# 3. Verify the ciphertext BEFORE decrypting. A corrupt download is caught here.
sha256sum -c asala-<timestamp>.dump.age.sha256

# 4. Decrypt with the private key. The passphrase, if the key is passphrase-
#    protected, is entered interactively and never appears in a command line,
#    a script, or a shell history.
age --decrypt --identity asala-backup-key.txt \
    --output restored.dump asala-<timestamp>.dump.age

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

The backup command should follow the convention already used by
`app.tracking.retention_sweep`, where the exit code is the contract with the
scheduler. That command defines `0` (ok), `1` (failed), `2` (bad
configuration) and `3` (already running). The table below **keeps those four
codes with the same meanings** and **adds one new code, `4`**, because a
backup job has a stage the sweep does not: a retention pass that can fail
independently of the backup itself.

| Code | Meaning | Operator action |
|---|---|---|
| `0` | The backup ran, the upload happened, and the remote verification passed. | Nothing. |
| `1` | The backup could not run: the database was unreachable, the dump failed, the encryption failed, the upload failed, or the **remote verification failed**. Nothing was published as a good backup. | Investigate. The backup is **not** usable. |
| `2` | The configuration was refused: the target was not authorized, the age public key was missing, or the Dropbox credentials were missing. | Fix the configuration. |
| `3` | Another backup is already running. Nothing was touched. | Nothing - normal under an overlapping schedule. |
| `4` | The retention pass failed. The backup itself is fine; the cleanup did not happen. | Investigate storage growth. The backup is **not** a failure. |

The distinction between `1` and `4` matters: a failed retention pass must
never make the workflow look like a failed backup, and must never trigger a
more aggressive cleanup.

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
| 4 | The backup command implementation and its tests | **Not started.** |
| 5 | The workflow file, with no active schedule | **Not started.** |
| 6 | The `asala_backup` role decision | **Not started.** |
| 7 | The data-retention obligation review | **Not started.** |
| 8 | The cost acceptance | **Not started.** |
| 9 | The first restore drill | **Not started.** |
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

**Planned, not yet created.** This table is a map of the work, not a list of
files that exist.

| Planned file | What it will contain | Status |
|---|---|---|
| `docs/BACKUP_OPERATIONS.md` | This document | **Created** |
| `backend/app/backup/__init__.py` | The package | **Not created** |
| `backend/app/backup/dump.py` | The dump, encrypt, upload, verify pipeline | **Not created** |
| `backend/app/backup/manifest.py` | The manifest and the naming rules | **Not created** |
| `backend/app/backup/retention.py` | The daily/weekly promotion and the safe deletion rules | **Not created** |
| `backend/app/backup/guard.py` | The fail-closed target gate, modelled on `backend/migrations/guard.py` | **Not created** |
| `backend/app/backup/restore.py` | The restore helper and the drill verification | **Not created** |
| `backend/tests/test_backup_*.py` | The tests | **Not created** |
| `.github/workflows/backup.yml` | The workflow, schedule commented out | **Not created** |

### Existing files this work will use, not modify

| File | What is used |
|---|---|
| `.github/workflows/dropbox-check.yml` | The Dropbox OAuth flow, the upload/download/checksum pattern, the secret names. |
| `.github/workflows/tracking-retention-sweep.yml` | The workflow shape: `permissions: contents: read`, `concurrency` with `cancel-in-progress: false`, the `ALLOW_PRODUCTION` gate, the schedule-commented-out convention. |
| `backend/migrations/guard.py` | The model for the fail-closed, target-bound authorization gate. |
| `backend/app/db.py` | `redact()` for safe logs, `LOCAL_HOSTS` for the host check. |
| `backend/app/tracking/retention_sweep.py` | The exit-code convention and the advisory-lock pattern for overlapping runs. |
| `.gitignore` | `backups/`, `restore-test/`, `*.dump`, `*.dump.*` and `*.age` already keep plaintext dumps and encrypted artifacts out of the repository. |

---

## 16. Unresolved questions for the owner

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

## 17. Related documents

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
