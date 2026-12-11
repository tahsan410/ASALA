# The admin area (M5)

How the owner signs in, how a picture is uploaded, and what the two owner-only
commands do. Everything here works against the real schema; **no migration was
needed**, because the tables (`staff_users`, `staff_mfa_credentials`,
`auth_sessions`, `staff_user_roles`, `audit_logs`, `product_images`) and the
role codes (`super_admin`, `admin`) already existed.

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
account. The first account is made by a local command (see section 5).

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

Only the role codes `super_admin` and `admin`. There is no permission matrix
in this milestone, and no other role code grants access. A signed-in staff
member without one of those two roles gets `403`.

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

All four need a signed-in `super_admin` or `admin`. There is no public upload
or delete route.

## 5. The owner-only commands

Five commands write to the database, so all of them refuse to run unless
`ASALA_ADMIN_BOOTSTRAP_DATABASE_URL` is set and the database it names is in
`ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE`. They never touch the production
branch by accident.

| Command | What it does |
|---|---|
| `bootstrap_super_admin` | makes the **first** super admin (once only) |
| `create_admin` | makes an **additional** staff account |
| `reset_mfa` | starts a new MFA enrollment for an existing account |
| `find_orphan_assets` | lists the Cloudinary assets no product uses (read-only) |
| `cleanup_orphan_assets` | removes the assets you name, with two confirmations |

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

A **second `super_admin`** is a deliberate act by someone who already holds the
role. It needs a live session token from an existing super admin:

```
.\.venv\Scripts\python -m app.admin.create_admin --super-admin
```

The token is read from the `ASALA_ADMIN_TOKEN` environment variable and is
checked against the session table: it must belong to a signed-in
`super_admin`, and it must not have expired. **The token is never written to
an audit row.** Clear the variable afterwards.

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

`ASALA_ADMIN_TOKEN` is only needed for the one-off moment when a second
`super_admin` is created. It is not a setting you keep.

See `backend/.env.example` for the full list with placeholders.
