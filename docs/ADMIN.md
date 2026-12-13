# The admin area (M5 and M6)

How the owner signs in, how a picture is uploaded, and who may do what.

The M5 milestone needed **no migration**: the tables (`staff_users`,
`staff_mfa_credentials`, `auth_sessions`, `staff_user_roles`, `audit_logs`,
`product_images`) and the role codes (`super_admin`, `admin`) already existed.

The **M6** milestone added the access control: a closed catalogue of
permissions, the explicit grants of one staff member, and the one designated
Owner. That needed **one new migration**, `0004_rbac`, which seeds the
catalogue, adds `staff_permissions` and `asala_owner_holder`, extends the staff
status with `suspended`, and adds the trigger that refuses a second
`super_admin`. See section 5.

## 1. The route

`/tfo331094` on the storefront. The path is hidden, not secret: the real
protection is the session token. The admin area shows no shop header, cart or
footer.

## 2. Signing in

Three things are asked for:

| Field | Why |
|---|---|
| e-mail | finds the staff account |
| password | checked with Argon2id |
| 6-digit code | the TOTP from the authenticator app |

The password is hashed with **Argon2id**. The TOTP secret is encrypted at rest
with a server-side key (`ASALA_ADMIN_TOTP_SECRET_KEY`). A sign-in that fails
five times in a row locks the account for fifteen minutes
(`ASALA_ADMIN_MAX_LOGIN_FAILURES`, `ASALA_ADMIN_LOCKOUT_MINUTES`).

There is **no public sign-up**. There is no route that creates a staff
account without the Owner. The first account is made by a local command (see
section 6).

### The session

The server makes a random token. The browser keeps it in `sessionStorage`, so
it disappears when the tab is closed. The server keeps **only the SHA-256 hash**
of it in `auth_sessions`. The token travels in the `Authorization: Bearer`
header and never in a URL, a query string, a log line or the page.

### MFA enrollment is not optional

A staff member whose `staff_mfa_credentials.enabled_at` is `NULL` has not
finished enrolling. Such an account **cannot sign in**, whatever the password
is. This is what stops an account that was created but never confirmed from
being used.

## 3. Who may change the shop

Since **M6** the access is decided by the **explicit grants on a named
account**, not by a role bundle. There is one **Owner**, who holds every
permission, and ordinary staff members, who hold exactly what the Owner
granted them. The full catalogue and the rules are in section 5.

The old role codes `super_admin` and `admin` still exist, but they are no
longer the thing that grants access. `super_admin` is now only a marker on
the one designated Owner.

Every write is written to `audit_logs` in the same transaction as the change.
An audit row never holds a password, a hash, a token, a TOTP secret or a
provisioning URI.

## 4. Pictures

### What the server accepts

The file is checked on the server, and the check is strict:

- The format is read from the **magic bytes**, not from the file name or the
  `Content-Type` header. JPEG, PNG and WEBP are accepted.
- **SVG is refused.** An SVG is a program, not a picture, and can carry
  script. XML-SVG is refused by the same rule.
- The picture is decoded completely. A file that is corrupt is refused.
- The file may not be larger than **10 MiB**.
- The sides must be between **200 and 6000 pixels**.
- Pillow's `MAX_IMAGE_PIXELS` is set to **40 million**, so a small file that
  unpacks into an enormous picture (a decompression bomb) is refused.

The public ID is made by the server. The uploaded file name never reaches
Cloudinary and can never end up in a delivery URL.

### The order of the writes

**Delete.** The database row is removed and **committed first**. Only then is
Cloudinary asked to destroy the asset. If Cloudinary refuses, the asset is
written down in `audit_logs` with the action
`product_image.asset_destroy_failed`, and the orphan can be found later.

**Upload.** The file goes to Cloudinary first, because the row needs the
public ID that the upload returns. If the database write then fails, the asset
is destroyed again. If that second destroy also fails, the orphan is written
down in `audit_logs` with the action
`product_image.upload_compensation_failed` — in a transaction of its own,
because the failed upload has already been rolled back.

### The routes

```
GET    /api/admin/products/{product_id}/images
POST   /api/admin/products/{product_id}/images
PATCH  /api/admin/products/{product_id}/images/{image_id}
DELETE /api/admin/products/{product_id}/images/{image_id}
```

All four need a signed-in staff member who holds the matching media
permission. There is no public upload or delete route.

| Route | Permission |
|---|---|
| `GET /api/admin/products/{product_id}/images` | `media.view` |
| `POST /api/admin/products/{product_id}/images` | `media.upload` |
| `PATCH /api/admin/products/{product_id}/images/{image_id}` | `media.update` |
| `DELETE /api/admin/products/{product_id}/images/{image_id}` | `media.delete` |

## 5. Who may do what (M6)

The access is decided by **explicit grants on a named account**, never by a role
bundle. There is one Owner and the rest are ordinary staff.

### The Owner

The Owner is named by **one row** in `asala_owner_holder`, not by a role code.
The Owner holds **every** permission, without a single grant row. The row is
written by the `designate_owner` command and by nothing else: no migration
designates an Owner and no web endpoint can.

Until an Owner is designated, `asala_owner_holder` is empty, nobody is the
Owner, and **every Owner-only endpoint answers `403`**. There is no
first-becomes-the-owner rule and no fallback.

### The permission catalogue

The catalogue is **closed**. Every code is defined in one place,
`backend/app/admin/permissions.py`, and it holds **24 codes**. A code that is
not in the catalogue is never granted and never accepted.

| Group | Codes | Who may hold them |
|---|---|---|
| Products | `products.view`, `products.create`, `products.update`, `products.archive` | the Owner and ordinary staff |
| Categories | `categories.view`, `categories.manage` | the Owner and ordinary staff |
| Inventory | `inventory.view`, `inventory.adjust` | the Owner and ordinary staff |
| Media | `media.view`, `media.upload`, `media.update`, `media.delete` | the Owner and ordinary staff |
| Staff | `staff.view`, `staff.create`, `staff.update`, `staff.suspend` | **the Owner only** |
| Orders | `orders.view`, `orders.update`, `orders.cancel`, `shipments.manage` | reserved for a later milestone |
| Payments | `payments.view`, `payments.verify` | reserved for a later milestone |
| Settings and audit | `settings.manage`, `audit.view` | **the Owner only** |

The `staff.*` codes and `settings.manage` and `audit.view` are **Owner-only**.
A regular Admin can never hold one, so a regular Admin can never create an
account, never grant a permission and never change anybody's access.

The six codes that are **reserved for a later milestone** are in the
catalogue, so the catalogue is whole and the codes are stable, but they may
not be **granted** yet. The staff manager does not offer them, and the
**server refuses them as well**: a grant naming one is answered with `403`
and the code `reserved_permission_forbidden`, whoever asks. The interface is
not a boundary on its own, so the rule lives in the service, where every
grant passes through it.

The refusal does not depend on who asks. The Owner may not grant a reserved
code either, because the code may not be granted *yet*, not because of who is
asking. The Owner still **holds** all 24 codes: the Owner holds the catalogue
through the one `asala_owner_holder` row and not through grants, so a
reserved code is still one the Owner may use.

### The rules the code enforces

- The Owner holds every permission. Everybody else holds exactly what was
  granted to that account, and nothing else.
- **No self-promotion.** Nobody may change their own permission set, not even
  the Owner.
- **No delegation.** A regular Admin cannot reach the staff area at all, so
  there is no way to hand the staff area on to somebody else.
- **No second Super Admin.** There is no command and no endpoint that creates a
  `super_admin`. The role belongs to the designated Owner, and the database
  refuses a second grant of it (`asala_guard_single_super_admin`).
- **The Owner account is protected.** It cannot be suspended and its
  permissions cannot be changed.
- A permission that is not in the catalogue is refused with `422`.
- **A reserved permission is refused with `403`**, for the Owner as well, and
  nothing is written. A row for a reserved code that somehow reached
  `staff_permissions` grants no access either, so it can never be used to
  escalate.
- Every change is written to `audit_logs` in the same transaction.

### The staff routes

Every route below needs the designated Owner, and answers `403` to everybody
else.

| Route | What it does |
|---|---|
| `GET /api/admin/staff` | every staff member and the permissions they hold |
| `GET /api/admin/staff/permissions` | the catalogue and the convenience groups |
| `POST /api/admin/staff` | creates one Admin or Staff account |
| `GET /api/admin/staff/{staff_id}` | one staff member |
| `PATCH /api/admin/staff/{staff_id}` | changes the name or the e-mail address |
| `POST /api/admin/staff/{staff_id}/suspend` | suspends the account |
| `POST /api/admin/staff/{staff_id}/reactivate` | lifts the suspension |
| `PUT /api/admin/staff/{staff_id}/permissions` | replaces the whole permission set |

`POST /api/admin/staff` does **not** set a password: a password typed into a
web page would travel through the browser. The account is created without one
and is given a password by the local `create_admin` command, and it is given
working MFA by `reset_mfa`. Until then it cannot sign in.

### One-time recovery codes

A successful MFA enrollment prints **eight one-time recovery codes**. Each one
is shown **once**, at enrollment, and only its Argon2id hash is kept, so a lost
sheet of codes is worthless. A code is spent the moment it is used, and a
recovery grants **no role and no permission**: it only restores MFA on an
account that already exists.

## 6. The owner-only commands

Six commands write to the database, so all of them refuse to run unless
`ASALA_ADMIN_BOOTSTRAP_DATABASE_URL` is set and the database it names is in
`ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE`. They never touch the production
branch by accident.

| Command | What it does |
|---|---|
| `bootstrap_super_admin` | makes the **first** super admin (once only) |
| `designate_owner` | names **the one** Owner (once only) |
| `create_admin` | makes an **additional** staff account |
| `reset_mfa` | starts a new MFA enrollment for an existing account |
| `recover_owner_mfa` | restores the Owner's MFA with a password **and** a recovery code |
| `find_orphan_assets` | lists the Cloudinary assets no product uses (read-only) |
| `cleanup_orphan_assets` | removes the assets you name, with two confirmations |
| `cleanup_e2e_accounts` | suspends the staff accounts the browser journey created |

### Making the first super admin

```
cd backend
.\.venv\Scripts\python -m app.admin.bootstrap_super_admin
```

The command asks for the e-mail address, the full name and the password **on
your own computer**. The password is never read from the environment and never
appears in the command line, so it cannot leak through the process list, the
shell history or a CI log.

Then it prints the provisioning URI for the authenticator app. **The URI holds
the TOTP secret. It is printed once and never stored in the database, never
logged and never written to an audit row.** Scan it, then type the 6-digit
code back into the command. Only then is `enabled_at` set, and only then can
the account sign in.

This command works only while no staff account exists at all. For every
account after the first, use `create_admin`.

### Making an additional staff account

```
cd backend
.\.venv\Scripts\python -m app.admin.create_admin
```

It asks for the e-mail address, the full name and the password on your own
computer, then waits for the text `CREATE ADMIN`.

The new account gets the role `admin`. It has **no working MFA yet**, so it
cannot sign in until you enroll it with `reset_mfa`. This is deliberate: a
half-made account must never be usable.

The command **cannot** create a `super_admin`. The `--super-admin` option was
removed: there is exactly one Super Admin in ASALA, and it is the designated
Owner. A second one is refused by the command and refused again by the
database trigger `asala_guard_single_super_admin`.

### Naming the one Owner

```
cd backend
.\.venv\Scripts\python -m app.admin.designate_owner owner@example.com
```

This names **the one** Owner of the shop, and it can only be done once. The
command refuses when an Owner is already designated, and when the named
account is missing, disabled or has no working MFA. It gives the account the
`super_admin` role, so the Owner is the only account that holds it, and it
writes the one row of `asala_owner_holder`.

A **migration never designates an Owner**: a migration must not guess which
account is the Owner's. The `asala_owner_holder` table is created empty on
purpose.

Related: `0004_rbac` was applied to the production Neon database by mistake.
The account is in `docs/INCIDENT_0004_RBAC_PRODUCTION.md`. Every online
migration now passes a fail-closed safety gate
(`backend/migrations/guard.py`) that requires an allow-listed database and a
target-bound authorization before it connects, and verifies the live
`current_database()` before any DDL. See `docs/MIGRATIONS.md`.

### Recovering the Owner's MFA

```
cd backend
.\.venv\Scripts\python -m app.admin.recover_owner_mfa
```

Use this when the Owner's authenticator phone is gone. It needs **two** things
and both must be right:

- the **account password**, and
- **one unused recovery code** — a one-time code that was printed once, at
  enrollment, and is kept only as a hash.

The recovery grants **nothing**. It re-enrols the MFA of the account that is
already designated Owner and keeps exactly the roles and permissions that
account had, so a recovery can never become an elevation. The code is spent
the moment it is used, and every step is written to the audit log.

### Starting a new MFA enrollment

Use this when an authenticator phone is lost or replaced.

```
cd backend
.\.venv\Scripts\python -m app.admin.reset_mfa owner@example.com
```

It works on one account, named on the command line, and it needs the database
guard to pass like every other owner-only command.

The account is put back to "not enrolled" (`enabled_at` is cleared) and a
**new** secret is made. The command then prints the provisioning URI and the
manual entry key **before** it asks for the 6-digit code, so you can add the
new secret to the authenticator app first and then type the code that app
shows. The secret is printed on your own terminal only: it is never logged and
never written to an audit row.

If the code is not accepted, the enrollment stays unfinished and the account
cannot sign in. Run the command again to try once more.

### Finding and removing orphaned Cloudinary assets

```
# Read-only. Lists the assets that no product image uses. It never calls Cloudinary.
.\.venv\Scripts\python -m app.admin.find_orphan_assets

# Removes assets. Only the public IDs named on the command line are considered.
.\.venv\Scripts\python -m app.admin.cleanup_orphan_assets --confirm <public id> ...
```

The cleanup needs `--confirm` **and** the exact text `DELETE ORPHANS` typed
back. It checks the database again right before every delete, so an asset that
a `product_images` row points at is never removed.

## 6. The settings

| Variable | Needed for |
|---|---|
| `ASALA_CLOUDINARY_API_KEY` | uploading and removing pictures |
| `ASALA_CLOUDINARY_API_SECRET` | uploading and removing pictures |
| `ASALA_CLOUDINARY_CLOUD_NAME` | building delivery URLs (public) |
| `ASALA_ADMIN_TOTP_ISSUER` | the name shown in the authenticator app |
| `ASALA_ADMIN_TOTP_SECRET_KEY` | encrypting the TOTP secrets |
| `ASALA_ADMIN_SESSION_TTL_MINUTES` | how long a session lasts |
| `ASALA_ADMIN_MAX_LOGIN_FAILURES` | how many wrong attempts lock an account |
| `ASALA_ADMIN_LOCKOUT_MINUTES` | how long the lock lasts |
| `ASALA_ADMIN_BOOTSTRAP_DATABASE_URL` | the owner-only commands |
| `ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE` | the owner-only commands |

`ASALA_ADMIN_TOTP_SECRET_KEY` is **required for local MFA**. Without it the
server cannot encrypt a TOTP secret, so enrolling MFA, seeding an MFA account
and signing in with a code all fail with "ASALA_ADMIN_TOTP_SECRET_KEY is not
set".

**Set it in the local, gitignored `backend/.env` before you enrol MFA or seed
an MFA account.** `backend/.env` is ignored by Git, so the real key never
leaves the machine; `backend/.env.example` carries only the empty placeholder.
Generate one with:

```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep the same key for the life of a local database: changing it makes every
stored secret undecryptable, and every existing account then needs a new MFA
enrollment.

`ASALA_ADMIN_TOKEN` is only needed for the one-off moment when a second
`super_admin` is created. It is not a setting you keep.

See `backend/.env.example` for the full list with placeholders.

## 7. The browser journey test

`frontend/e2e/adminStaff.e2e.mjs` drives the real admin pages in a real
browser: the Owner signs in, the staff tab opens, a staff member is created,
the permission set is changed, an account is suspended and reactivated, and a
regular Admin is refused.

```powershell
cd frontend
npm run test:e2e:admin-staff
```

**What it needs**

| Thing | Why |
|---|---|
| A running backend on `127.0.0.1:8099` | the journey goes through the Vite proxy |
| A running frontend on `5173` | `npm run dev` |
| A local PostgreSQL database | the accounts and the Owner holder live there |
| Google Chrome installed | Playwright's own Chromium cannot be downloaded here |

**The accounts.** The journey needs one designated Owner and one regular Admin,
both with working MFA. The credentials come from the environment first:

| Variable | Meaning |
|---|---|
| `OWNER_EMAIL`, `OWNER_PASSWORD`, `OWNER_SECRET` | the designated Owner |
| `STAFF_EMAIL`, `STAFF_PASSWORD`, `STAFF_SECRET` | a regular Admin |

If those are not set, the journey reads them from the file named by
`JOURNEY_ENV`, and from `backend/_journey_env.txt` by default. The file is
`KEY=VALUE` per line. It holds test credentials for a throwaway local
database, so it is in `.gitignore` and must never be committed.

The file may be written as UTF-8 or as UTF-16: the journey reads the byte
order mark and decodes it accordingly. A missing key is reported **by name
only**, never by value.

### Cleaning up the accounts the journey creates

Every run creates one staff account, named `browser-<digits>@example.com`. To
put them out of the way:

```powershell
cd frontend
npm run test:e2e:admin-staff:clean
```

or, from `backend`:

```powershell
.\.venv\Scripts\python -m app.admin.cleanup_e2e_accounts --database=asala_rbac_test --confirm
```

`--database=<name>` names the **local** database to clean. The password is
taken from the app's own `ASALA_DATABASE_URL` setting, so it never appears in
the command line or in the shell history. Without `--database` the command uses
`ASALA_ADMIN_BOOTSTRAP_DATABASE_URL` instead.

**It is deliberately narrow.** The command:

* is checked by `app.admin.db_guard`, so it refuses to run against the
  production Neon database, against a pooled host, and against
  `ASALA_APP_ENV=production`. This holds for a `--database` target too: the
  guard has the last word either way;
* only matches the journey's own e-mail pattern, so a real account is never
  caught by a broad prefix match;
* skips the designated Owner;
* **suspends** the accounts instead of deleting them, because a staff account
  is a record and this project never deletes one;
* writes one audit row per cleaned account.

Use `--dry-run` first to see what would change. Without `--confirm` nothing is
written.
