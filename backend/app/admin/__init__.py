"""Admin authentication and product-image management (M5).

Gate 0 of this module is the staff login: Argon2id password + TOTP second factor,
an opaque bearer token stored only as a SHA-256 hash, and role-based authorization
on the role codes `super_admin` and `admin` (docs/MVP_SCOPE.md 5).

Nothing in this package is reachable without a valid session, and no Cloudinary
secret ever leaves the server.
"""
