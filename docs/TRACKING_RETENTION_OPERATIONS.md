# Tracking Retention Operations

How the `tracking_failures` table is cleaned up, how to run the cleanup, how
to schedule it, and how to keep public tracking switched off until the
cleanup is proven to work.

**Public tracking stays disabled until this document's checklist is complete.**
`ASALA_TRACKING_ENABLED` defaults to `false`, and it must stay `false` until
the scheduler is running and a sweep has been verified against production.

---

## 1. What the cleanup is for

`tracking_failures` is a log of **failed** attempts at the public order
tracking. It holds only keyed hashes - never an order number, never a phone
number, never an address - but a log that never shrinks is still a log that
grows without bound.

The table is deliberately *not* protected by the never-delete trigger and is
not in `policy.NEVER_DELETE_TABLES`. Its rows are meant to disappear.

**The rule that matters most.** Retention may never be shorter than the
rate-limit window. The window is 15 minutes. A row deleted while it could
still be counted against a guest would reset that guest's counter, so the
retention is measured in hours and the floor is **one hour** - four times the
window. The floor is enforced in code (`validate_retention_hours`), not only
written down here.

---

## 2. How the cleanup command works

```
python -m app.tracking.retention_sweep
```

The command does **one** sweep and exits. It is meant to be called by a
scheduler over and over.

**What it does, in order:**

1. Validates the retention setting. A setting below the one-hour floor is
   refused **before the database is touched at all**.
2. Takes a PostgreSQL advisory lock (`pg_try_advisory_lock`). If another
   sweep already holds it, this one does nothing and exits.
3. Finds the rows whose `failed_at` is older than the cutoff, oldest first,
   bounded by `--max-rows`.
4. Deletes those rows by primary key, and commits. **The whole sweep is one
   transaction**: if anything fails, the transaction is rolled back and the
   table is never left half-deleted.
5. Releases the advisory lock and closes the connection.

**What it never touches.** Only `tracking_failures`. The orders, the payments,
the stock, the catalogue and the audit log are not its business, and there is
a test that records the row count of every business table before and after a
sweep to prove it.

**Idempotency.** A sweep that finds nothing to delete deletes nothing. A
second sweep right after the first is a no-op. Running the command more often
than the retention period is safe.

**The advisory lock and why it is released explicitly.** A PostgreSQL
session-level advisory lock belongs to the *connection*, not to the SQLAlchemy
`Session`. Closing a session returns the connection to the pool **still
holding the lock**, so relying on the session close to free it would leave
the lock held until the pool happened to close that connection - and every
later sweep would refuse to run. The sweep therefore unlocks explicitly, and
the command closes its own connection when it is done.

### Options

| Option | Meaning |
|---|---|
| `--retention-hours N` | Override `ASALA_TRACKING_RETENTION_HOURS`. Values below 1 are refused. |
| `--max-rows N` | Override the batch bound. Default `5000`. |
| `--dry-run` | Report what would be deleted. Changes nothing. |
| `--check-readiness` | Check that the cleanup is operational. Changes nothing. Exits `0` when ready, `1` when not. |

### Exit codes

These are the contract with the scheduler.

| Code | Meaning | What the operator should do |
|---|---|---|
| `0` | The sweep ran. It may have deleted nothing. | Nothing. |
| `1` | The sweep could not run: the database was unreachable, or the deletion failed. The transaction was rolled back. | Investigate. Repeated failures mean the cleanup is not operational and tracking must stay off. |
| `2` | The retention setting was refused. A configuration error. | Fix `ASALA_TRACKING_RETENTION_HOURS` or the flag. |
| `3` | Another sweep is already running. Nothing was touched. | Nothing - this is normal under an overlapping schedule. |

### Output

The sweep prints one line and nothing private:

```
status=ok deleted=3 remaining=1 retention_hours=1
```

It carries the deleted count, the remaining count, the retention and the
status. It never carries a database URL, a password, an order number, a phone
number or a hash. Failures go through `app.db.redact`, so a connection string
that appears inside an exception is scrubbed before it is printed.

---

## 3. Required environment variables

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `ASALA_DATABASE_URL` | **yes** | - | The database the sweep runs against. In production this is the same Neon URL the API uses. |
| `ASALA_TRACKING_RETENTION_HOURS` | no | `24` | How long a failed attempt is kept. May never be below `1`. |

The sweep needs **no** tracking secret. It deletes rows by age and never
reads a hash, so `ASALA_TRACKING_HMAC_SECRET` and `ASALA_TRACKING_PEPPER`
are not required to run it. The readiness check needs the database only.

`ASALA_TRACKING_ENABLED` is **not** read by the sweep. Turning the cleanup on
and turning the tracking on are two separate decisions.

---

## 4. Running it locally

Against a disposable local database:

```powershell
cd backend

# The database URL must point at the local database.
$env:ASALA_DATABASE_URL = "postgresql://postgres:<password>@127.0.0.1:5432/asala_local"

# See what would happen. Changes nothing.
.\.venv\Scripts\python -m app.tracking.retention_sweep --check-readiness
.\.venv\Scripts\python -m app.tracking.retention_sweep --dry-run

# Do it.
.\.venv\Scripts\python -m app.tracking.retention_sweep

# Check the exit code.
$LASTEXITCODE
```

The command works against **any** database it is pointed at, including
production, because it only deletes rows that have aged out of a log table.
Point it at the right database.

---

## 5. The recommended schedule

### The cost reality for THIS repository

**The repository is private and the account is on the GitHub Free plan.**
That changes everything, and an earlier draft of this document got it
wrong by assuming GitHub Actions was free. It is free for **public**
repositories. This one is private, so every run is billed.

The measured facts, taken from GitHub's own billing documentation:

| Fact | Value | Source |
|---|---|---|
| Included compute on GitHub Free | **$12 per month** | GitHub Actions billing docs |
| Linux 2-core (`ubuntu-latest`) rate | **$0.006 per minute** | Actions runner pricing docs |
| What that buys | 2,000 Linux minutes | GitHub Actions billing docs |
| Rounding | "GitHub rounds the minutes and partial minutes **each job** uses up to the nearest whole minute." | Actions runner pricing docs |
| No payment method | "If your account does not have a valid payment method on file, **usage is blocked** once you consume the included compute usage." | GitHub Actions billing docs |

**The rounding rule is the whole story.** The sweep itself takes about
**2.3 seconds** (measured locally against PostgreSQL 18.4). But GitHub bills
the *job*, not the work in it, and rounds each job up to a whole minute. So a
sweep that does nothing at all still costs one minute.

That gives a hard arithmetic ceiling:

| Schedule | Runs/month | Billable minutes | Cost | Fits the $12? |
|---|---|---|---|---|
| Every 5 minutes | 8,640 | 8,640 | **$51.84** | No - over by $39.84 |
| **Every 10 minutes** | 4,320 | 4,320 | **$25.92** | **No - over by $13.92** |
| **Every 30 minutes** | 1,440 | 1,440 | **$8.64** | **Yes** |
| Every 60 minutes | 720 | 720 | $4.32 | Yes |

**The 10-minute schedule does not fit.** This is not a rounding detail that
can be optimised away, because the job's own runtime is already far below
the one-minute floor.

And the consequence of exceeding it is worse than a bill. The repository has
no payment method, so GitHub **blocks** the runs once the $12 is spent. The
cleanup would stop, silently, partway through the month - and because the
tracking table just stops shrinking, nothing would announce it.

### The schedule that fits: every 30 minutes

```cron
7,37 * * * *
```

Every 30 minutes costs **$8.64/month**, which is inside the $12 allowance
with room to spare for the repository's other workflows.

**Is 30 minutes good enough for the cleanup?** Yes, and here is why. The
retention is measured in **hours** - the default is 24 hours, and the floor
is 1 hour. A sweep that runs every 30 minutes keeps the table within half
an hour of its target size, against a target that is itself measured in
hours. The sweep is bounded at 5,000 rows per run, so a backlog is worked
off over several runs rather than one enormous transaction. Nothing about
the rate limit depends on the sweep frequency, because a row is only
deleted once it is **past the retention**, which is far outside the
15-minute rate-limit window.

The 5-10 minute requirement in the task was written for a *free* scheduler.
On a free tier it is not achievable, and pretending otherwise would have
produced a workflow that silently stops working.

**Do not run the sweeps closer together than the schedule allows.** The
advisory lock refuses an overlapping run (exit code `3`), so a too-frequent
schedule is safe but produces noisy "skipped" lines.

### Which scheduler

The project stack is Cloudflare Pages (site), a Render free web service (API),
Neon PostgreSQL, Cloudinary and GitHub (`docs/DECISIONS.md`). Two schedulers
were evaluated against the $0 launch plan.

#### Option A - GitHub Actions scheduled workflow (recommended)

| Property | Value | Source |
|---|---|---|
| Cost | **$0 for a public repository.** For a **private** repository the minutes are billed: $12 included on GitHub Free, and the runs are **blocked** once that is spent if there is no payment method. | GitHub Actions billing docs |
| Fits a 10-minute schedule? | **No.** $25.92/month against a $12 allowance. | Calculated from the official rates |
| Fits a 30-minute schedule? | **Yes.** $8.64/month. | Calculated from the official rates |
| Minimum interval | **5 minutes** - `*/10 * * * *` is comfortably above it. | GitHub `schedule` event docs |
| Schedule syntax | POSIX cron, 5 fields, UTC by default. | GitHub `schedule` event docs |
| Overlap protection | **Built in** via the `concurrency` key, so a slow run does not stack with the next one. Plus the advisory lock in the database as a second line of defence. | GitHub Actions docs |
| Failure reporting | A failed run is visible on the Actions tab and can raise a notification. | GitHub Actions docs |
| Secrets | Repository secrets are injected into the runner environment and are masked in the logs. | GitHub Actions docs |

**Limitations, stated plainly:**

- **Runs can be delayed.** GitHub's own documentation says the `schedule`
  event "can be delayed during periods of high loads", and that "if the load
  is sufficiently high enough, some queued jobs may be dropped". The
  guidance is to schedule off the top of the hour, which the cron above
  does. For a cleanup whose retention is in hours, a delay of several
  minutes does not matter.
- **The runs are blocked when the allowance runs out.** This is the serious
  one for a private repository with no payment method. The cleanup would
  stop without a bill and without a notification, so the monitoring below
  is not optional.
- **A public repository's scheduled workflows are automatically disabled after
  60 days without repository activity.** For a private repository this does
  not apply. If the repository is ever made public, the owner must re-enable
  the workflow periodically, or accept that the cleanup stops.
- **The workflow must exist on the default branch** and only the default
  branch is ever scheduled.
- **The runner needs the database URL**, which means the production database
  credential has to live in the repository's secret store. This is a real
  trade-off: it puts a production credential in GitHub rather than only in
  Render.

#### Option B - Render Cron Job

| Property | Value | Source |
|---|---|---|
| Cost | **Not free.** "There is a minimum monthly charge of **$1 per cron job service**", billed prorated by the second while running. | Render Cron Jobs docs |
| Overlap protection | **Built in.** Render guarantees "at most one run of a given cron job is active at a given time", and delays the next run until the active one finishes. | Render Cron Jobs docs |
| Long-run cap | An active run is stopped after 12 hours. | Render Cron Jobs docs |
| Environment variables | Set on the service, so the database URL stays in Render alongside the API's own configuration. | Render Cron Jobs docs |
| Failure reporting | Render's cron jobs list "failure notifications". | Render pricing docs |

**Limitations, stated plainly:**

- **It breaks the $0 plan.** $1/month is not $0, and the price is a floor,
  not an estimate: a cron job is billed per second of runtime with a $1
  monthly minimum. This is the reason Option A is recommended.
- A cron job can only be created in the Render dashboard; it is not
  infrastructure-as-code here, because the project has no `render.yaml`.

#### Recommendation

**GitHub Actions, on a 30-minute schedule, with `concurrency` set.**

It fits the $12 included allowance with room to spare ($8.64/month), it has
built-in overlap protection, it fails loudly on the Actions tab, and it
needs no paid plan.

The database credential does have to live in GitHub's secret store. If the
owner prefers to keep the production credential only inside Render, Option B
is the right trade at $1/month - and the cleanup's reliability matters more
than the dollar. Option B also has no included-usage ceiling to run into,
because it is billed per second of runtime rather than per job.

**The workflow file exists but its schedule is commented out.** Nothing runs
on a timer yet, and no production secret has been created. Enabling it is a
production change that needs the owner's approval.

---

## 6. What the scheduler invocation should look like

**The workflow file is prepared and lives at
`.github/workflows/tracking-retention-sweep.yml`.** Its `schedule:` block is
commented out, so it cannot run on a timer today. It can only be run by hand,
and a hand run has to name its own disposable database unless the owner has
explicitly allowed the secret.

The file does five things, and only these five things.

```yaml
name: Tracking retention sweep

on:
  # COMMENTED OUT until the owner approves the cost and the production
  # configuration. A 10-minute schedule costs $25.92/month against a $12
  # allowance, and the runs would be BLOCKED partway through the month.
  # schedule:
  #   - cron: '7,37 * * * *'

  workflow_dispatch:
    inputs:
      database_url:   # for a disposable-database test run
      dry_run:

concurrency:
  group: tracking-retention-sweep
  cancel-in-progress: false

jobs:
  sweep:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.13'
      # Three packages, not the whole application.
      - name: Install the sweep dependencies
        run: |
          python -m pip install --quiet \
            "sqlalchemy>=2.0,<3" "pydantic-settings>=2.6,<3" "psycopg[binary]>=3.2.3,<4"
      - name: Resolve the database URL
        id: database
        env:
          SECRET_DATABASE_URL: ${{ secrets.ASALA_DATABASE_URL }}
          ALLOW_PRODUCTION: ${{ vars.ALLOW_PRODUCTION }}
          INPUT_DATABASE_URL: ${{ inputs.database_url }}
        run: |
          # A manual input wins; then the secret, but only behind the gate.
          ...
      - name: Run the sweep
        working-directory: backend
        env:
          ASALA_DATABASE_URL: ${{ steps.database.outputs.url }}
          ASALA_TRACKING_RETENTION_HOURS: '24'
        run: python -m app.tracking.retention_sweep
```

**Five rules the invocation keeps.**

1. **The database URL comes from a secret**, never from a literal in the
   workflow file. GitHub masks secret values in the logs; a literal would
   not be masked and would end up in the repository history.
2. **The sweep's exit code is the signal.** A non-zero exit fails the step,
   which turns the run red on the Actions tab. A `continue-on-error: true`
   would hide exactly the failure the owner needs to see.
3. **The concurrency group prevents overlap.** `cancel-in-progress: false`
   matters: cancelling a half-finished sweep would be worse than letting it
   run. The advisory lock in the database is the second line of defence.
4. **The URL is never printed.** The secret is written to the step's
   `$GITHUB_OUTPUT`, which is a file and not the log, and the sweep redacts
   any exception message before printing it.
5. **Only the minimal dependencies are installed.** The full
   `requirements.txt` pulls in FastAPI, Pillow, Cloudinary and cryptography
   and roughly doubles the install time for no benefit. Measured locally:
   about 63 seconds for the full set against about 32 seconds for the
   minimal one.

**The safety gate.** A manual run with no `database_url` input and no
`ALLOW_PRODUCTION` variable is **refused**. Reaching the production
database needs two deliberate steps - adding the secret to the repository
*and* setting the `ALLOW_PRODUCTION` repository variable to exactly `yes`.
The comparison is an exact match, so a typo or the wrong case refuses. The
variable is deliberately not a secret, so the decision is visible and
auditable in the repository settings.

**No cron job has been created and no secret has been added.**

---

## 7. Monitoring and failure handling

### What "healthy" looks like

A healthy sweep prints:

```
status=ok deleted=N remaining=M retention_hours=24
```

- `deleted` rises and falls with the traffic. A shop with no tracking
  failures deletes `0` every time, and that is normal.
- `remaining` stays roughly flat. If it climbs steadily, the sweep is not
  running often enough, or is failing.

### What to watch

| Signal | Where | What it means |
|---|---|---|
| The run is red | GitHub Actions tab | The sweep exited non-zero. Read the log. |
| `status=skipped reason=already_running` | The log | Exit code `3`. Another sweep held the lock. Normal occasionally, noisy constantly means the schedule is too tight. |
| `status=refused reason=bad_retention` | The log | Exit code `2`. The retention setting is below the floor. Fix it. |
| `status=failed reason=...` | The log | Exit code `1`. The database was unreachable or the delete failed. The transaction was rolled back. |
| `remaining` grows without bound | The row count | The cleanup is not keeping up. |

### Checking the table by hand

```sql
-- How many rows are there, and how old is the oldest one?
SELECT count(*) AS rows, min(failed_at) AS oldest FROM tracking_failures;

-- How many rows are older than the retention?
SELECT count(*) FROM tracking_failures WHERE failed_at < now() - interval '24 hours';
```

### Repeated failures

**Repeated failures mean the cleanup is not operational, and public tracking
must stay disabled.** The owner should be notified by the Actions
notification, or by an external monitor on the workflow's status.

The failure modes are worth knowing:

- **The database is unreachable from the runner.** The runner has no route
  to the database, or the URL is wrong. The message is redacted, so it names
  the problem without leaking the URL.
- **The secret is missing.** `ASALA_DATABASE_URL` is not set in the
  repository secrets, or was rotated and the workflow was not updated.
- **The retention is refused.** Exit code `2`. The setting is below the
  one-hour floor.

### What happens to the data when the cleanup fails

Nothing is lost. The sweep is one transaction, so a failure rolls back and
the rows stay where they were. The only consequence of a failing cleanup is
that the table grows, which is a capacity problem and not a correctness
problem. It is a problem worth fixing before the tracking is enabled,
because an unbounded table on Neon is a bill that grows without limit.

---

## 8. Verifying a successful sweep

Before enabling tracking, the owner should be able to point at a sweep that
ran against the production database and did what it said.

1. **The readiness check passes.**

   ```powershell
   python -m app.tracking.retention_sweep --check-readiness
   ```

   Every check must be `ok`:

   ```
   [ok] retention_setting: the retention is 24 hours, which is at least the 1-hour floor and longer than the 15-minute rate-limit window
   [ok] table_exists: the table tracking_failures exists
   [ok] lock_is_free: the advisory lock is free, so a sweep can take it
   [ok] dry_sweep_runs: a dry sweep can run; the table holds N row(s), ...
   status=ready failed_checks=none checks=4
   ```

   The exit code is `0`.

2. **A real sweep runs and reports.**

   ```
   status=ok deleted=3 remaining=1 retention_hours=24
   ```

   The exit code is `0`.

3. **The table really did shrink.** Run the `count(*)` query above and
   compare it with what the sweep reported.

4. **A repeated sweep is a no-op.**

   ```
   status=ok deleted=0 remaining=1 retention_hours=24
   ```

5. **The scheduler has fired at least a few times** and the runs are green.

---

## 9. Keeping tracking disabled until the cleanup is operational

`ASALA_TRACKING_ENABLED` defaults to `false`, and the public tracking
endpoint answers `503` while it is `false`. That is the intended state until
the checklist below is complete.

**The order matters.** The cleanup goes first; the tracking goes second.

- [ ] The sweep command runs against the production database and reports
      `status=ok`.
- [ ] The readiness check reports `status=ready`.
- [ ] The scheduler workflow file exists and has been reviewed. Its
      `schedule:` block is still commented out.
- [ ] The **cost** has been accepted: a 30-minute schedule is $8.64/month
      against the $12 included allowance. A 10-minute schedule is $25.92
      and does **not** fit.
- [ ] The scheduler has been configured with the database URL as a **secret**,
      and the `ALLOW_PRODUCTION` repository variable has been set to `yes`.
- [ ] The `schedule:` block has been uncommented and the workflow committed
      to the default branch.
- [ ] The scheduler has fired at least a dozen times and every run is green.
- [ ] The row count in `tracking_failures` is flat or falling.
- [ ] The owner knows how they will be told if the sweep starts failing.
- [ ] The owner knows that the runs are **blocked** once the $12 allowance is
      spent, so the allowance needs watching before the middle of the month.
- [ ] The tracking secrets (`ASALA_TRACKING_HMAC_SECRET`, `ASALA_TRACKING_PEPPER`)
      are set, and the rotation overlap is correct - see
      `docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md`.
- [ ] Only then is `ASALA_TRACKING_ENABLED` set to `true`.

**Turning the tracking on is a separate, explicit decision.** It is not part
of the cleanup, and it must not be bundled with it.

**Turning the tracking off is always safe.** The endpoint answers `503` and
the failures keep being counted; the cleanup keeps working.

---

## 10. Where the code lives

| File | What is in it |
|---|---|
| `backend/app/tracking_retention.py` | The retention floor, the cutoff, the bounded purge. The rules, with no command and no output. |
| `backend/app/tracking/retention_sweep.py` | The command: the lock, the transaction, the exit codes, the output. |
| `backend/app/tracking/readiness.py` | The readiness checks that gate the tracking. |
| `backend/tests/test_tracking_retention_pg.py` | The tests, against a real local PostgreSQL. |
| `backend/tests/test_tracking_sweep_workflow.py` | The tests that check the workflow file itself is safe. |
| `.github/workflows/tracking-retention-sweep.yml` | The prepared workflow. Its schedule is commented out. |

Related: `docs/M8_TRACKING_RATE_LIMIT_MIGRATION.md` (the migration and the
secret rotation), `docs/DECISIONS.md` (the hosting stack).
