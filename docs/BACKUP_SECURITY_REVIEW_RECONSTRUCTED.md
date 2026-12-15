# ASALA Local Backup — Reconstructed Security Review

**Subject:** the Phase 1 local-only backup implementation
(`backend/app/backup/`), as it stood **before** the C1/C2/H1/H2/H3/M1 fixes.
**Review date:** the original review was requested on 2026-12-15.
**This document:** a **fresh, independent review** of the reconstructed
pre-fix source. It is not the original report, which was never persisted.

The finding IDs here are **new** (`R-01` … `R-15`). They deliberately do not
reuse `C1`/`H1`/`M2`/`L1` etc., because those IDs belong to a lost document
and this review was conducted from the source, not from that document.

---

## 1. How the pre-fix source was recovered

The original review request was recovered from the editor's session store
(`%APPDATA%\Puku\puku-planning.sqlite`, table `planning_state`, column
`works[*].evidence[].summary`). Its assistant **report** was never written to
disk, and no Canvas artifact contains it.

The pre-fix **source** survived in the retained tool-result transcripts
(`%USERPROFILE%\.puku\tool-results\`), written 2026-12-15 15:21 — the review
run. The transcripts preserve the files exactly as they were read by the
reviewer, with original line numbers.

| Module | Transcript | Recovered |
|---|---|---|
| `backend/app/backup/guard.py` | `call_function_5o76itew3d2l_1.txt` | lines 1–191, complete |
| `backend/app/backup/pipeline.py` | `call_function_97ayrlucvg1d_1.txt` | lines 1–542, complete |
| `backend/app/backup/manifest.py` | `call_function_tl107rsnweiy_1.txt` | lines 1–177, complete |
| `backend/app/backup/crypto.py` | `call_function_c1wyqw3zsj7t_1.txt` | lines 1–302, complete |
| `backend/app/backup/tools.py` | `call_function_imvy4fglnbj8_1.txt` | lines 1–165, complete |
| `backend/app/backup/cli.py` | `call_function_nc4ivbyvr0h5_1.txt` | lines 1–275, complete |
| `backend/tests/test_backup_pipeline_pg.py` (pre-fix) | `call_function_nlv567hf3n8o_1.txt` | lines 1–617, complete |

`call_function_qf3at33ulmhi_1.txt` is **not** backup source. It is
`docs/INCIDENT_0004_RBAC_PRODUCTION.md` plus a repository-secrets scan. It is
the *context* for the review: it documents why the backup guard was written
as a separate, fail-closed gate rather than reusing `migrations/guard.py`.
The third transcript named in the request therefore contributed context, not
code.

### 1.1 Coverage statement

**All six production modules and the pre-fix test file were recovered
completely and in full.** Every module begins at line 1 with its docstring
and ends at its final line (`guard.py` → `verify_connected_database`;
`pipeline.py` → `__all__`; `manifest.py` → `utc_now`; `crypto.py` →
`decrypt_file`; `tools.py` → `environment_with_path`; `cli.py` → the
`__main__` guard).

**Nothing is missing.** No gap was filled by guessing.

Two things were **not** recoverable and were therefore not reviewed:

1. `backend/app/backup/__init__.py` and the pre-fix `backend/app/config.py`
   backup settings block — these were not read during the review run. The
   configuration surface is therefore reviewed only through the CLI's use of
   `settings.backup_*`, not as a standalone object.
2. The pre-fix `test_backup_guard.py` and `test_backup_cli_pg.py`. The
   review request named "all three new backup test files"; only the
   pipeline test file was read into a transcript. Focus area 9 is therefore
   assessed against the pipeline tests and the CLI source.

---

## 2. Scope and method

The review request (`work d6ae192c`) asked for a read-only, security-focused
review of:

> `guard.py`, `tools.py`, `crypto.py`, `manifest.py`, `pipeline.py`, `cli.py`,
> all three new backup test files

across nine focus areas:

1. Fail-closed database target validation and actual connected identity
2. Command injection and subprocess argument handling
3. age key handling, including post-quantum identity conversion
4. Plaintext dump lifecycle and cleanup on every failure path
5. Manifest integrity, checksum verification and path traversal
6. Restore safety and refusal of non-empty databases
7. Temporary file permissions and secret leakage through logs/errors
8. Windows-specific path and subprocess behavior
9. Whether the reported restore test genuinely proves the intended guarantees

**Method.** Every line of the reconstructed pre-fix source was read against
the nine focus areas. Each candidate finding was then checked against the
current (post-fix) tree to establish whether it is still reachable, and
against the recovered pre-fix test suite to establish whether it was covered.
No file was modified. No database was contacted. No key was generated. No
migration was run.

### 2.1 Severity scheme

| Severity | Meaning |
|---|---|
| **Critical** | Directly causes data exfiltration, data loss, or production corruption. |
| **High** | A security boundary the code claims to enforce is not enforced. |
| **Medium** | A real defect with bounded impact, or a defence that is weaker than documented. |
| **Low** | Hardening, robustness or correctness; no direct security breach. |
| **Informational** | Observation only; no action required. |

Every finding below is tagged **Confirmed**, **Potential** or
**Informational**. "Confirmed" means the vulnerable behaviour is present in
the reconstructed source and reachable through a documented code path.

---

## 3. Findings summary

| ID | Severity | Area | Title | Status |
|---|---|---|---|---|
| R-01 | **Critical** | 1, 6 | `restore_backup` has no target guard at all | Confirmed |
| R-02 | **High** | 4, 7 | Plaintext dump written world-readable (`0o666`) | Confirmed |
| R-03 | **High** | 3, 7 | Converted PQ identity written to the shared temp directory | Confirmed |
| R-04 | **High** | 3 | Identity-conversion leak: caller owns the cleanup | Confirmed |
| R-05 | **High** | 5 | Manifest digest, not the sidecar, is the integrity authority | Confirmed |
| R-06 | **Medium** | 5 | Manifest fields are never validated (types, formats, values) | Confirmed |
| R-07 | **Medium** | 5 | Unknown manifest fields are silently discarded | Confirmed |
| R-08 | **Medium** | 5 | Artifact name pattern does not match the produced name | Confirmed |
| R-09 | **Medium** | 1 | `created_at_utc` records local time, not UTC | Confirmed |
| R-10 | **Medium** | 8 | Pooled-host detection uses a substring match | Confirmed |
| R-11 | **Medium** | 1, 6 | No `pg_dump`/`pg_restore` version compatibility check | Confirmed |
| R-12 | **Medium** | 2 | `pg_dump`/`pg_restore` receive the URL on the command line | Confirmed |
| R-13 | **Low** | 9 | The restore tests never exercise an unsafe restore target | Confirmed |
| R-14 | **Low** | 8 | `find_postgres_tool` picks the newest version, not the matching one | Confirmed |
| R-15 | **Low** | 2 | `age` output is captured but the encrypted artifact is written by `age` itself | Informational |

---

## 4. Confirmed findings

### R-01 — Critical — `restore_backup` has no target guard at all

**Area:** 1 (fail-closed target validation), 6 (restore safety)
**File:** `backend/app/backup/pipeline.py`, `restore_backup()` — pre-fix lines 399–441

**Description.** The pre-fix `restore_backup()` parses the target URL and
checks only that it has a database name:

```python
parsed = make_url(target_url)
if not parsed.database:
    raise RestoreTargetError("Refused: the restore target has no database name.")

engine = create_engine(parsed)
```

`resolve_backup_target()` and `verify_connected_database()` are never called.
The pre-fix `guard.py` has no notion of a restore target at all — the string
`restore` does not appear in `resolve_backup_target`'s source.

**Exploit / failure scenario.** The CLI exposes the target as an argument:

```
python -m app.backup.cli restore --artifact <a> --target-url <url> --identity <k>
```

An operator (or a script, or a copied runbook) passes the production
connection string — the exact mistake that
`docs/INCIDENT_0004_RBAC_PRODUCTION.md` records for Alembic. Because the
backup guard is bypassed on this path, the Neon/pooled/allow-list rules never
apply. The only remaining protection is `target_is_empty()`: the restore is
refused if the target holds public base tables.

That protection is **not** sufficient. A production ASALA database whose
tables live in a non-`public` schema, or one that is mid-provisioning and
empty, passes the emptiness check and receives a `pg_restore`. Worse, the
emptiness check runs *after* the engine connects, so the connection to
production has already been made.

**Impact.** `pg_restore` writes DDL and rows into a live database. The
restored artifact is one customer's data restored under another customer's
name — the same data-integrity failure the guard's own docstring calls "a
data exfiltration event" (`guard.py` lines 3–6). A pooled host would also be
accepted, so `current_database()` could not have proved identity even if it
were checked.

**Remediation.** Apply the existing fail-closed guard to the restore path
before any engine is created, and add restore-specific allow-lists
(`ASALA_BACKUP_RESTORE_ALLOWED_DATABASE`, `ASALA_BACKUP_RESTORE_ALLOWED_HOSTS`)
that fall back only to the *backup* allow-lists and never to
`ASALA_DATABASE_URL`. Verify the connected database's identity with
`verify_connected_database()` before the emptiness check. Map the refusal to
a distinct non-zero exit code.

---

### R-02 — High — Plaintext dump written world-readable

**Area:** 4 (plaintext lifecycle), 7 (temporary file permissions)
**File:** `backend/app/backup/pipeline.py` — pre-fix lines 206, 459;
`backend/app/backup/crypto.py` — pre-fix lines 232, 275

**Description.** The pre-fix pipeline creates the dump's working directory
with `tempfile.mkdtemp()` and the decrypted plaintext with
`tempfile.mkstemp()`:

```python
workdir = Path(tempfile.mkdtemp(prefix="asala-backup-"))
plain_dump = workdir / "dump.sql"
```

Both standard-library helpers create the item with the process umask in
force. On a default Unix install (`umask 022`) that is mode `0o644` for the
directory and `0o600` for the `mkstemp` file — but the **directory** is
`0o755`, so any local user can list it, and on a default Windows install the
directory inherits the shared temp-directory ACL.

The plaintext itself (`dump.sql`) is created by `pg_dump --file`, inside that
directory, so it inherits the directory's permissive mode. This is the file
that contains **every customer row in plaintext**.

The pre-fix `crypto.py` writes its staging files with `mkstemp` into
`output.parent` — the artifact output directory — which is fine for the
ciphertext but is the same permissive helper.

**Exploit / failure scenario.** On a shared or multi-user host (a jump box, a
build agent, a CI runner with a shared home directory), any local account can
read the plaintext dump for the duration of the `pg_dump` → `age` window, and
again during the `age -d` → `pg_restore` window. There is no cleanup on
abrupt termination — `shutil.rmtree(..., ignore_errors=True)` in a `finally`
block does not run if the process is killed.

**Impact.** Complete plaintext disclosure of the customer database to any
local user, and persistent plaintext if the process is killed mid-run. This
is the highest-volume secret the tool handles.

**Remediation.** Create the working directory and every file inside it with
restrictive modes **at creation** (`os.mkdir(..., mode=0o700)`,
`os.open(..., O_CREAT | O_EXCL, 0o600)`) — never create-then-chmod, which
leaves a race window. On Windows, reduce the DACL to the current user
(`icacls /inheritance:r /grant <user>:(F)`), since `os.chmod` on Windows does
not alter the access control list at all. Centralise this in one helper so
every sensitive temporary item is covered.

---

### R-03 — High — Converted post-quantum identity written to the shared temp directory

**Area:** 3 (age key handling), 7 (secret leakage)
**File:** `backend/app/backup/crypto.py` — pre-fix lines 186–189

**Description.** Converting a native post-quantum identity writes the
private key straight into the shared system temp directory:

```python
converted = Path(tempfile.gettempdir()) / f"asala-age-identity-{os.urandom(8).hex()}.txt"
```

The name is random but the **location** is the shared temp directory, and the
file is created by `age-plugin-pq` with that process's umask — `0o644` on a
default Unix install. The file contains the owner's **age private key** in
plugin form.

**Exploit / failure scenario.** Any local user on the machine can list the
temp directory and read the private key. The key is the sole decryption
credential for every backup artifact, so reading it defeats the encryption of
the entire backup history.

**Impact.** Total loss of confidentiality for every backup artifact, plus
the ability to decrypt any future artifact. The key is long-lived and is the
owner's offline recovery material, so this is not recoverable by rotating a
short-lived credential.

**Remediation.** Write the converted identity into a private directory
created with mode `0o700` (Windows: reduced DACL), and create the file with
`O_CREAT | O_EXCL` and mode `0o600`. Never place key material directly in a
shared location.

---

### R-04 — High — Identity-conversion leak: the caller owns the cleanup

**Area:** 3 (age key handling), 4 (cleanup on every failure path)
**File:** `backend/app/backup/crypto.py` — pre-fix lines 161–204, 271–299

**Description.** The pre-fix `prepare_identity()` returns a path and documents
that "the caller is responsible for deleting it":

```python
def prepare_identity(identity_path, *, age_executable) -> Path:
    ...
    # The name is random and in the system temporary directory, and it is
    # deleted in the `except` branch and by the caller in the `finally`.
    return converted
```

`decrypt_file()` then deletes it in its own `finally`:

```python
finally:
    if created_temp:
        prepared.unlink(missing_ok=True)
```

The cleanup is therefore split across two owners. Any error raised **between**
the conversion and `decrypt_file`'s `finally` — for example a failure in
`output.parent.mkdir(parents=True, exist_ok=True)` at line 274, or
`tempfile.mkstemp` at line 275 — leaves the converted private key on disk
with no owner responsible for removing it.

**Exploit / failure scenario.** `mkdir` fails because the output directory
cannot be created (permissions, a full disk, a path conflict). The exception
propagates. `decrypt_file`'s `finally` never runs, because the failure
occurred before the `try` block at line 280. The converted private key stays
in the temp directory indefinitely.

**Impact.** A persistent private-key file on disk, in a location that is
world-listable, surviving the operation that created it.

**Remediation.** Make the conversion a **context manager** that owns its own
lifecycle: the private key is created and deleted inside the `with` block, so
every exit path — success, exception, early return — removes it. The caller
must never be responsible for deleting a secret.

---

### R-05 — High — Manifest digest, not the sidecar, is the integrity authority

**Area:** 5 (manifest integrity, checksum verification)
**File:** `backend/app/backup/pipeline.py` — pre-fix lines 285–350

**Description.** The pre-fix `verify_artifact()` computes the artifact's real
SHA-256 (`actual = sha256_file(artifact_path)`) but never compares it to the
**sidecar** digest. It compares it to the digest recorded in the
**manifest**:

```python
expected, named = read_checksum(checksum_path)   # sidecar parsed...
...
actual = sha256_file(artifact_path)
...
if manifest.artifact_sha256 != actual:           # ...but the MANIFEST decides
    raise BackupError(...)
```

The sidecar's `expected` value is stored in the result and never compared to
anything. The caller then checks `verification.ok`, which is
`expected_sha256 == actual_sha256` — the sidecar digest against the artifact
— so the sidecar *is* consulted, but **after** the manifest check, and only
in `restore_backup()`:

```python
verification = verify_artifact(...)
if not verification.ok:
    raise BackupError("Refused: the artifact does not match its checksum. ...")
```

**Exploit / failure scenario.** The manifest is a plain JSON file in the same
directory as the artifact. An attacker who can write to that directory — or
who supplies a replacement artifact set — can replace the manifest with one
recording the digest of the attacker's artifact, and update the sidecar to
match. Both checks then pass, because the manifest's digest is derived from
the same substituted bytes.

The security property the `.sha256` sidecar is supposed to provide — a
digest that can be checked **without** the private key, and that is
independent of the manifest — is not actually enforced. The sidecar is
decorative.

**Impact.** The integrity check can be satisfied by data that was never
independently attested. A corrupted or substituted artifact is not detected
by the mechanism designed to detect it.

**Remediation.** Make the sidecar authoritative: parse it strictly, require
its filename to equal the artifact's filename, compute SHA-256 over the
artifact's exact bytes, and require the **sidecar** digest to equal the
computed digest — before the manifest is even loaded. Then require the
manifest's digest and size to agree with the artifact. Verification must
happen before decryption or restore.

---

### R-06 — Medium — Manifest fields are never validated

**Area:** 5 (manifest integrity)
**File:** `backend/app/backup/manifest.py` — pre-fix lines 120–171

**Description.** The pre-fix `BackupManifest` is a frozen dataclass with a
`from_json()` that checks exactly two things: the schema version matches, and
no required field is missing.

There is **no `validate()` method**. Nothing checks:

- that `dump_size_bytes` / `artifact_size_bytes` are integers and
  non-negative;
- that `dump_format` is `"custom"`;
- that `artifact_sha256` is 64 lowercase hex characters;
- that `created_at_utc` is a UTC timestamp in the documented format;
- that `source_host`, `source_database`, `pg_dump_version` and `age_recipient`
  are non-empty;
- that `dump_completed` and `upload_verified` are booleans.

A manifest is a dataclass instance constructed from arbitrary JSON, and
`dataclasses` performs no type checking at construction.

**Exploit / failure scenario.** A hand-edited or programmatically generated
manifest with `"dump_format": "sql"`, `"artifact_sha256": "not-a-digest"`,
`"created_at_utc": "yesterday"` or `"dump_size_bytes": -1` is accepted. The
manifest is the artifact's own description of itself; a manifest that
disagrees with reality in any field other than the two that happen to be
checked is silently believed.

**Impact.** The manifest cannot be relied on as evidence of what an artifact
is. Any consumer that trusts a manifest field — an operator reading the
`pg_dump_version`, or a future retention tool — can be misled.

**Remediation.** Add a `validate()` method that enforces every documented
field: required, correctly typed, correctly formatted, in range, and
consistent with the artifact. Call it from `from_json()` so every path that
reads a manifest is covered. Reject unknown fields as well as missing ones.

---

### R-07 — Medium — Unknown manifest fields are silently discarded

**Area:** 5 (manifest integrity)
**File:** `backend/app/backup/manifest.py` — pre-fix lines 155–161

**Description.**

```python
known = {f for f in cls.__dataclass_fields__}
missing = known - set(data)
if missing:
    raise ValueError(...)
return cls(**{k: data[k] for k in known})
```

The check is one-directional. `set(data) - known` — the fields present in
the file that the dataclass does not define — is never examined.

**Exploit / failure scenario.** A manifest carrying extra fields is accepted,
and the extra fields are silently dropped. A field such as
`"upload_verified": true` on a schema that does not define it, or an
attacker-supplied `"approved_by": "owner"`, is discarded without a trace. A
manifest that has been tampered with to add a field is indistinguishable from
one that has not.

This also means a **future** schema addition is not detected by an older
reader: a `schema_version` bump is caught, but a manifest that adds a field
without bumping the version is read as if it were the old shape, with the new
field silently discarded.

**Impact.** Manifest tampering is not detected. Silent field loss can mislead
a reader into believing an artifact has fewer properties than it does.

**Remediation.** Reject unknown fields explicitly, listing them in the
refusal message, so that any manifest whose shape is not exactly the expected
shape is refused.

---

### R-08 — Medium — Artifact name pattern does not match the produced name

**Area:** 5 (path/filename handling), 8 (Windows path behaviour)
**File:** `backend/app/backup/manifest.py` — pre-fix lines 43–45, 57–68, 71–73

**Description.** The pre-fix module is internally contradictory:

```python
ARTIFACT_NAME_PATTERN = re.compile(r"^asala-\d{4}-\d{2}-\d{2}T\d{6}Z\.dump\.age$")

def artifact_paths(directory, timestamp):
    stem = artifact_stem(timestamp)          # -> "asala-2026-12-20T031500Z"
    base = directory / stem
    return {
        "artifact":  base.with_name(base.name + ".age"),          # asala-...Z.age
        "checksum":  base.with_name(base.name + ".age.sha256"),
        "manifest":  base.with_name(base.name + ".age.meta.json"),
    }
```

The pattern requires the `.dump.age` suffix; the code produces `.age`. The
docstring (lines 5–8) also documents `.dump.age`.

`is_artifact_name()` therefore returns `False` for **every artifact the tool
actually produces**.

**Exploit / failure scenario.** Any consumer that validates an artifact name
against `is_artifact_name()` — a restore tool, a retention sweep, an
operator script — rejects every legitimate artifact and accepts nothing.
Conversely, a name-based safety check that is never satisfied is a check that
silently stops protecting anything: a caller that treats "not an artifact
name" as "not my concern" will skip validation on files it believes are
irrelevant.

**Impact.** The name contract is broken. Depending on how a caller handles a
`False`, this is either a total failure to process artifacts or a silently
skipped validation.

**Remediation.** Make one pattern the single source of truth, and derive it
from the same constant that builds the path, so the two cannot drift. The
format stays `asala-<UTC timestamp>.age`. Correct the docstring and every
example to match.

---

### R-09 — Medium — `created_at_utc` records local time, not UTC

**Area:** 1 (fail-closed validation), 8 (Windows-specific behaviour)
**File:** `backend/app/backup/pipeline.py` — pre-fix line 233

**Description.**

```python
created_at_utc=moment.astimezone(tz=None).isoformat(timespec="seconds"),
```

`astimezone(tz=None)` converts to the **machine's local timezone**, then
serialises with that zone's offset. The field is named `created_at_utc` and
`docs/BACKUP_OPERATIONS.md` documents it as UTC. The correct expression is
`astimezone(timezone.utc)`.

This is a genuine defect on **any** machine whose local zone is not UTC. On
this project's Windows host the zone is `+06:00`, so the manifest records
`2026-12-20T09:15:00+06:00` for a moment that is `2026-12-20T03:15:00Z` —
and the artifact filename, produced by `artifact_stem()` (which *does* use
`timezone.utc`), says `asala-2026-12-20T031500Z`.

**Exploit / failure scenario.** The manifest and the filename describe the
same moment in two different zones. Any consumer that compares them — or that
orders artifacts by the manifest timestamp — gets a wrong answer, and the
error is silent. A backup taken at 03:15 UTC is recorded as 09:15 local; a
daily artifact set taken at different times of day across a DST change
produces timestamps that do not sort.

**Impact.** The manifest's timestamp is wrong by the local UTC offset. This
is also a portability defect: the same code produces different manifests on
different machines.

**Remediation.** Use `astimezone(timezone.utc)`. Validate the field's format
on read so a non-UTC value is refused rather than believed.

---

### R-10 — Medium — Pooled-host detection uses a substring match

**Area:** 1 (fail-closed target validation)
**File:** `backend/app/backup/guard.py` — pre-fix lines 86–88

**Description.**

```python
def _is_pooled_host(host: str) -> bool:
    lowered = host.lower()
    return "-pooler" in lowered or "pooler" in lowered
```

The bare substring `pooler` matches anywhere in the hostname. A legitimate
hostname containing those letters — `poo.ler.example.com` — is refused, and
more importantly the check is a *heuristic on a name* rather than a property
of the connection.

**Exploit / failure scenario.** The rule exists because "a pooled session is
not bound to one database, so `current_database()` cannot prove identity."
That property belongs to the **connection**, not the hostname. A proxy or
PgBouncer endpoint named `pgbouncer.internal`, `rds-proxy.corp`, or a
managed pooler named `pool.prod.internal` is **not** caught by either
substring, so it is admitted, and the identity check that follows cannot
prove which database the session is bound to.

Conversely a host named `pool.example.com` is refused for the wrong reason,
which trains operators to override the guard.

**Impact.** The fail-closed guarantee is enforced by string matching on an
attacker- or operator-chosen name. It is bypassable by naming, and it
produces false refusals.

**Remediation.** Keep the name check as a cheap pre-filter, but make the
authoritative check a property of the live connection — for example, refuse
when the session reports a pooled or non-session-bound state, and rely on
`current_database()` to prove identity. Treat the substring list as
defence in depth, not as the control.

#### Resolution — the finding above overstates the risk

**This section supersedes the wording above.** The original text says the
check "is bypassable by naming" and is "the fail-closed guarantee". Both
statements were measured and neither holds as written, so a later reader
should not take the original wording as the final position.

**Measured behaviour** (pure string logic, no connection attempted):

| Host | Name check fires | Outcome |
|---|---|---|
| `pgbouncer.internal` | No | Admitted **only** because it is on the allow-list |
| `pool.prod.internal` | No | Admitted **only** because it is on the allow-list |
| `poo.ler.example.com` | No | Admitted **only** because it is on the allow-list |
| `db.example-pooler.com` | Yes | Refused early |

The finding above is **correct** that the name check misses poolers whose
names lack the substring, and **correct** that it refuses a legitimate host
for the wrong reason. But it is **not** a bypass: the name check is not the
control. A pooled host that is not on the allow-list is refused by the
allow-list, and a pooled host that *is* on the allow-list was admitted by a
deliberate operator decision — the name check could be deleted entirely
without changing the outcome for that host.

**The real security boundary is the pair**: the allow-lists (operator
intent) and `verify_connected_database` (live proof that the session is
bound to the named database). The name check is a third, redundant layer.

**The one genuine residual limitation:** for an allow-listed pooled host,
`current_database()` is the only remaining guarantee, and on a pooler in
transaction-pooling mode that name is **not guaranteed** to identify the
database the dump actually came from. This is a limitation of the identity
check, not of the name check, and the name check cannot fix it — it only
happens to catch two of the possible names. No technical pooler detection
was attempted, because libpq offers no reliable portable way to ask "am I
behind a pooler?", and a half-working detection would be a false sense of
assurance.

**What was done:** the helper was renamed `_is_pooled_host` →
`_looks_like_a_pooled_host_name`, the guard's module docstring was rewritten
to state the real boundary and the limitation, and the refusal message now
says the host *looks like* a pooled host and that this is a check on the
name. The check itself still refuses, exactly as before — **no behaviour
change**. See `docs/BACKUP_SECURITY_REMEDIATION_PLAN.md` section 4 and
`docs/BACKUP_OPERATIONS.md` → "The backup target boundary".

---

### R-11 — Medium — No `pg_dump`/`pg_restore` version compatibility check

**Area:** 1, 6 (restore safety)
**File:** `backend/app/backup/pipeline.py` — pre-fix lines 130–140, 399–527

**Description.** The pre-fix code records the `pg_dump` version in the
manifest (`pg_dump_version=_pg_dump_version(tools)`) and never compares it to
the local `pg_restore` version. `docs/BACKUP_OPERATIONS.md` lists
"`pg_restore` from a `pg_dump` version **the same as or newer**" as a restore
prerequisite, and describes `pg_dump_version` as "the check that prevents a
version mismatch at restore time".

No such check exists. The restore runs `pg_restore` unconditionally.

**Exploit / failure scenario.** A dump taken by `pg_dump` 17.x is restored by
`pg_restore` 16.x. The archive format is version-specific, so the restore
fails, or — worse — succeeds partially, leaving a target database holding
some objects and not others. The operator's `pg_restore --list` pre-check
(line 471) verifies only that the archive is *readable*, not that it is
readable by *this* `pg_restore`.

**Impact.** A restore can fail late, after the target has been connected to
and partially written, or produce a silently incomplete database. The
documented prerequisite is unenforced.

**Remediation.** Parse both versions, compare them component by component
numerically (`18.10` is newer than `18.4`), and refuse the restore before
`pg_restore` is invoked when the local tool is older. Refuse when either
version cannot be determined — never skip the check silently.

---

### R-12 — Medium — `pg_dump`/`pg_restore` receive the URL on the command line

**Area:** 2 (command injection and subprocess argument handling)
**File:** `backend/app/backup/pipeline.py` — pre-fix lines 106–115, 483–490

**Description.** The connection string is passed as a command-line argument:

```python
cmd = [tools.pg_dump, "--format=custom", "--no-owner", "--no-acl",
       "--file", str(output_path), "--dbname", url]
```

and for the restore:

```python
cmd = [tools.pg_restore, "--no-owner", "--no-acl",
       "--dbname", _restore_url(target_url), str(plain_dump)]
```

**Command injection.** Not exploitable: `subprocess.run` is called with a
list and no `shell=True`, so the URL is never interpreted by a shell. This
part of the design is sound and should be kept.

**But the argument is visible.** On Linux and macOS, every process's command
line is readable by any local user through `/proc/<pid>/cmdline` or `ps`.
The connection string contains the username and password. During the entire
`pg_dump` and `pg_restore` run — which for a real database is minutes — the
production or backup credentials are exposed to every local account.

**Impact.** Credential disclosure through the process table. The severity is
tied to how much of the secret is in the URL: a `.env` with a password in the
URL discloses it; a `.pgpass`-based connection discloses only the username.

**Remediation.** Prefer a connection service file or the `PGPASSWORD`/
`.pgpass` mechanism, so the credential never appears in the argument vector.
Where that is not possible, document the exposure and prefer the shortest
possible window.

---

### R-13 — Low — The restore tests never exercise an unsafe restore target

**Area:** 9 (whether the restore test genuinely proves the intended guarantees)
**File:** `backend/tests/test_backup_pipeline_pg.py` — pre-fix lines 505–590

**Description.** This is the focus area the review request called out
specifically. The pre-fix restore tests are:

| Test | Target used |
|---|---|
| `test_a_restore_reproduces_the_schema_and_the_rows` | a freshly created local database |
| `test_a_restore_into_a_non_empty_database_is_refused` | `seeded_source` — a **local** URL |
| `test_a_restore_into_a_missing_database_is_refused` | a local URL with a bogus database name |
| `test_a_restore_refuses_a_corrupted_artifact_before_touching_the_database` | a fresh local database |

Every target is local and, except for the non-empty case, empty. **No test
passes a remote, pooled, Neon-shaped or non-allow-listed target to
`restore_backup()`.**

**Exploit / failure scenario.** The suite passes while R-01 is fully
exploitable. The tests assert that a restore refuses a *non-empty* target —
which is a real guarantee — but they give the impression that restore
target safety is covered. It is not: the guard for the restore path did not
exist, and no test could have detected its absence.

This is the same class of gap as `docs/INCIDENT_0004_RBAC_PRODUCTION.md`:
the mechanism that reached production was untested, so the untested path
reached production.

**Impact.** A false sense of coverage over the highest-consequence path in
the tool. A regression that removes the restore guard would keep the suite
green.

**Remediation.** Add tests that drive `restore_backup()` with a
Neon-shaped host, a pooled host, a malformed URL, a missing allow-list, and a
target outside the allow-list, and assert each is refused **before** any
connection is opened and before `pg_restore` runs. Use a spy on the
subprocess call so the test proves the restore command was never invoked.

---

### R-14 — Low — `find_postgres_tool` picks the newest version, not the matching one

**Area:** 8 (Windows-specific path and subprocess behaviour)
**File:** `backend/app/backup/tools.py` — pre-fix lines 104–146

**Description.** The Windows discovery walks `C:\Program Files\PostgreSQL\*`
and selects the **highest version number**:

```python
newest = max(found, key=version_key)
```

Its own docstring justifies this as "so the tool that matches the server is
the one that is found" — but selecting the newest installed client does not
match the server; it merely selects the newest client present. If the server
is PostgreSQL 16 and 18 is also installed, the tool used is 18.

**Exploit / failure scenario.** This is the mechanism that makes R-11
reachable in practice: the backup is taken with `pg_dump` 18 and restored
with `pg_restore` 18, while the server is 16 — a combination that fails at
restore time rather than at backup time.

**Impact.** Version drift between the dump and the restore, and between the
client and the server, surfaced at the worst possible moment (a restore).

**Remediation.** Let the operator pin the client version explicitly, and
prefer the version that matches the target server where it can be detected.
Where the version cannot be determined, fail loudly rather than silently
choosing the newest.

---

### R-15 — Informational — `age` writes the artifact file itself

**Area:** 2 (subprocess argument handling)
**File:** `backend/app/backup/crypto.py` — pre-fix lines 216–255

**Description.** `encrypt_file()` creates a staging file with `mkstemp` and
passes it to `age --output`, then moves it into place. The staging file is
created empty by Python and then **written by the external `age` process**,
which opens it with its own permissions.

Because `age` truncates and writes an existing file rather than creating it,
the file's mode is the one Python gave it — but that mode is the umask
default, not an explicit restrictive one. This is the same weakness as R-02,
seen from a second angle.

No exploit beyond R-02: the file holds ciphertext, not plaintext, and its
final destination is the operator's chosen artifact directory.

**Impact.** Minor. The staging ciphertext briefly has permissive permissions.

**Remediation.** Covered by the R-02 remediation — create the staging file
with an explicit restrictive mode at creation.

---

## 5. What the pre-fix code did well

A review that lists only defects is not a review. The pre-fix implementation
got several things right, and these should not be lost:

- **The guard is genuinely fail-closed and well ordered.** `guard.py` checks
  the cheapest, most decisive conditions first (pooled, then remote, then
  allow-lists) and refuses everything when an allow-list is empty. The
  docstring's ordering rationale is correct and worth preserving.
- **`current_database()` is verified, not just the URL.** `verify_connected_database()`
  checks the live database identity after connecting, which is the right
  defence against a URL that points somewhere else.
- **No `shell=True` anywhere.** Every subprocess call uses an argument list.
  The command-injection surface for focus area 2 is genuinely closed.
- **External tool output is never echoed into errors.** `pg_dump`, `pg_restore`
  and `age` failures report only the exit code, with an explicit comment
  explaining why the tool's own message is withheld. This correctly protects
  the connection string and the key.
- **The plaintext dump is deleted in a `finally` block** on both the backup
  and the restore path.
- **The artifact is verified before it is decrypted**, and the decrypted
  archive is checked with `pg_restore --list` before the real restore runs.
- **The sidecar filename is checked** against the artifact's name
  (`pipeline.py` line 320), so a sidecar naming a different file is refused.
- **The CLI redacts every message** through `app.db.redact` before printing or
  logging.
- **The manifest deliberately contains no URL, password, key or customer
  data** — the field set is well chosen.

---

## 6. Finding-to-focus-area map

| Focus area | Findings |
|---|---|
| 1. Fail-closed target validation, connected identity | R-01, R-09, R-10, R-11 |
| 2. Command injection, subprocess arguments | R-12, R-15 |
| 3. age key handling, PQ identity conversion | R-03, R-04 |
| 4. Plaintext dump lifecycle, cleanup on failure | R-02, R-04 |
| 5. Manifest integrity, checksum, path traversal | R-05, R-06, R-07, R-08 |
| 6. Restore safety, non-empty target refusal | R-01, R-11 |
| 7. Temp file permissions, secret leakage | R-02, R-03 |
| 8. Windows path and subprocess behaviour | R-08, R-09, R-10, R-14 |
| 9. Does the restore test prove its guarantees | R-13 |

Every one of the nine focus areas produced at least one finding.

---

## 7. Status in the current tree

Each finding was re-checked against the present `backend/app/backup/`. This
table is an **observation of the current code**, not a claim about the work
that produced it.

| ID | Severity | Current state |
|---|---|---|
| R-01 | Critical | **Fixed.** `restore_backup` calls `resolve_backup_target` and `verify_connected_database`; `allowed_databases`/`allowed_hosts` are parameters; the CLI resolves restore-specific allow-lists that fall back only to the backup lists. |
| R-02 | High | **Fixed.** `backend/app/backup/securetemp.py` creates directories with mode `0o700` and files with `O_CREAT\|O_EXCL` and `0o600` at creation; Windows DACLs are reduced. |
| R-03 | High | **Fixed.** The converted identity is written inside a private directory, not the shared temp directory. |
| R-04 | High | **Fixed.** `prepared_identity` is a context manager that owns the cleanup on every exit path. |
| R-05 | High | **Fixed.** The sidecar is authoritative: the digest is parsed strictly and compared with the artifact's computed SHA-256 before the manifest is loaded. |
| R-06 | Medium | **Fixed.** `BackupManifest.validate()` enforces types, formats, ranges and non-empty values. |
| R-07 | Medium | **Fixed.** Unknown fields are refused and named in the refusal. |
| R-08 | Medium | **Fixed.** The pattern matches the produced name, `asala-<timestamp>.age`. |
| R-09 | Medium | **Fixed.** `created_at_utc` uses `astimezone(timezone.utc)`. |
| R-10 | Medium | **Partially addressed.** The name substring check remains a pre-filter, but the restore path now applies the full guard and verifies the connected database. A pooler named without "pooler" in the hostname is still admitted by name. |
| R-11 | Medium | **Fixed.** `backend/app/backup/pgversion.py` parses both versions and refuses an older `pg_restore` before the restore command runs. |
| R-12 | Medium | **Open.** The connection string is still passed as a command-line argument to `pg_dump` and `pg_restore`. |
| R-13 | Low | **Fixed.** `test_backup_restore_guard_pg.py` drives `restore_backup` with unsafe targets and asserts refusal before any connection. |
| R-14 | Low | **Open.** `find_postgres_tool` still selects the newest installed version. |
| R-15 | Informational | **Fixed.** Staging files are narrowed to the current user before anything is written into them. |

Two findings remain open — R-12 and R-14 — and one is only partially
addressed, R-10. Both open findings are **Medium and Low**, and neither is a
path to data exfiltration or corruption on its own.

---

## 8. Residuals and recommendations

1. **R-12 (credential visibility in the process table)** — the most
   actionable remaining item. A `PGPASSFILE` or a connection service file
   removes the password from the argument vector.
2. **R-14 (client version selection)** — with R-11 fixed, an incompatible
   pair is now refused rather than silently mishandled, which downgrades this
   from a data-integrity risk to an operational one. Pinning the client
   version would remove the surprise.
3. **R-10 (pooled-host detection)** — the substring check should be
   documented as a pre-filter, not as the control, so that nobody later
   "simplifies" it away.
4. **The Linux permission paths are unverified on a POSIX host.** The
   POSIX-only assertions in the secure-temp suite are skipped on Windows and
   cannot be satisfied there — `os.chmod` on Windows does not set POSIX mode
   bits at all. They need one CI run on a Linux runner to be trusted.
5. **The backup CI workflow installs no `age`**, so the age-dependent backup
   tests skip in CI, and it pins `postgres:16` as the service while the
   runner's client tools may be a different major version — which is exactly
   the drift R-11 and R-14 are about.

---

## 9. Boundaries observed

- **No file was modified** while producing this review. The only file written
  is this report.
- No database was connected to. No Neon, remote or pooled target was
  contacted.
- No key was generated. No secret was printed. No credential value appears in
  this document.
- No migration was run. No deployment, commit, push, merge or PR.
- The review used only the recovered transcripts and the current working tree
  for read-only comparison.
