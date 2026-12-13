"""Custom RBAC: the permission catalogue, per-staff grants and the single Owner.

This revision adds what the Owner decided for the admin area:

1. **The permission catalogue.** `permissions` already existed but was empty and
   nothing ever read it. It is filled here with the 24 permission codes that
   the admin API enforces. The catalogue itself lives in
   `app/admin/permissions.py`; this file only seeds the rows.

2. **Per-staff grants.** `staff_permissions` says which permissions one named
   account holds. `role_permissions` says what a role carries, but the access
   that counts is the explicit grant on the account.

3. **The single Owner.** `asala_owner_holder` holds exactly one row, and the row
   names the Owner. The Owner is therefore identified by a row and not by a
   role code, which is why a second `super_admin` can never become the Owner.
   The table is created EMPTY on purpose: a migration must never guess which
   account is the Owner's. The `designate_owner` command writes the row.

4. **The database-level guard.** `asala_guard_single_super_admin` refuses a
   second `super_admin` grant even when the row is inserted directly, so the
   "at most one super admin" rule does not depend on the application code.

5. **A suspended staff status.** `staff_users.status` gained 'suspended', so a
   staff member can be paused and lifted again. The change only extends the
   existing CHECK; the existing 'active' and 'disabled' rows are untouched.

Nothing here touches the products, the orders, the stock or the public
catalogue, and nothing here changes an existing row. The Owner's account, its
role and its MFA credential are not read, written or rotated by this migration.
"""
from alembic import op

revision = "0004_rbac"
down_revision = "0003_reference_data"
branch_labels = None
depends_on = None


# The permission codes, in the order the Owner sees them. The catalogue with
# the descriptions lives in app/admin/permissions.py; this list must match it.
PERMISSION_CODES = (
    "products.view",
    "products.create",
    "products.update",
    "products.archive",
    "categories.view",
    "categories.manage",
    "inventory.view",
    "inventory.adjust",
    "media.view",
    "media.upload",
    "media.update",
    "media.delete",
    "staff.view",
    "staff.create",
    "staff.update",
    "staff.suspend",
    "orders.view",
    "orders.update",
    "orders.cancel",
    "shipments.manage",
    "payments.view",
    "payments.verify",
    "settings.manage",
    "audit.view",
)

# The permission that names the Owner. The table holds one row, so the Owner
# is a fact of the database and not a role that a command can hand out.
CREATE_STAFF_PERMISSIONS = """
CREATE TABLE staff_permissions (
    staff_user_id uuid NOT NULL,
    permission_id uuid NOT NULL,
    granted_by_staff_id uuid,
    granted_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_staff_permissions PRIMARY KEY (staff_user_id, permission_id),
    CONSTRAINT fk_staff_permissions_staff_user_id_staff_users
        FOREIGN KEY (staff_user_id) REFERENCES staff_users (id) ON DELETE CASCADE,
    CONSTRAINT fk_staff_permissions_permission_id_permissions
        FOREIGN KEY (permission_id) REFERENCES permissions (id) ON DELETE RESTRICT,
    CONSTRAINT fk_staff_permissions_granted_by_staff_id_staff_users
        FOREIGN KEY (granted_by_staff_id) REFERENCES staff_users (id) ON DELETE RESTRICT
)
"""

CREATE_OWNER_HOLDER = """
CREATE TABLE asala_owner_holder (
    id boolean NOT NULL DEFAULT true,
    staff_user_id uuid NOT NULL,
    designated_at timestamptz NOT NULL DEFAULT now(),
    designated_by_staff_id uuid,
    CONSTRAINT pk_asala_owner_holder PRIMARY KEY (id),
    CONSTRAINT ck_asala_owner_holder_single_row CHECK (id),
    CONSTRAINT uq_asala_owner_holder_staff_user_id UNIQUE (staff_user_id),
    CONSTRAINT fk_asala_owner_holder_staff_user_id_staff_users
        FOREIGN KEY (staff_user_id) REFERENCES staff_users (id) ON DELETE RESTRICT,
    CONSTRAINT fk_asala_owner_holder_designated_by_staff_id_staff_users
        FOREIGN KEY (designated_by_staff_id) REFERENCES staff_users (id) ON DELETE RESTRICT
)
"""

# The database-level guard: at most one super_admin, whatever the application
# does. The Owner's own grant is allowed; a second one is refused.
GUARD_SINGLE_SUPER_ADMIN = """
CREATE OR REPLACE FUNCTION asala_guard_single_super_admin() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_super_admin_id uuid;
    v_existing uuid;
    v_owner_id uuid;
BEGIN
    SELECT id INTO v_super_admin_id FROM roles WHERE code = 'super_admin';
    IF v_super_admin_id IS NULL OR NEW.role_id <> v_super_admin_id THEN
        RETURN NEW;
    END IF;

    -- The Owner, when one is designated, is the only one who may hold it.
    SELECT staff_user_id INTO v_owner_id FROM asala_owner_holder LIMIT 1;

    SELECT staff_user_id INTO v_existing
      FROM staff_user_roles
     WHERE role_id = v_super_admin_id
     LIMIT 1;

    IF v_existing IS NOT NULL AND v_existing <> NEW.staff_user_id THEN
        RAISE EXCEPTION 'only one super_admin may exist (the Owner is already %)', v_existing
          USING ERRCODE = 'restrict_violation';
    END IF;

    IF v_owner_id IS NOT NULL AND v_owner_id <> NEW.staff_user_id THEN
        RAISE EXCEPTION 'the super_admin role belongs to the designated Owner only'
          USING ERRCODE = 'restrict_violation';
    END IF;

    RETURN NEW;
END;
$$
"""

CREATE_TRIGGER_SINGLE_SUPER_ADMIN = (
    "CREATE TRIGGER trg_staff_user_roles_single_super_admin BEFORE INSERT OR UPDATE ON staff_user_roles "
    "FOR EACH ROW EXECUTE FUNCTION asala_guard_single_super_admin()"
)


def upgrade() -> None:
    # 1. The catalogue.
    for code in PERMISSION_CODES:
        op.execute(
            "INSERT INTO permissions (code, description) VALUES "
            f"('{code}', NULL) ON CONFLICT (code) DO NOTHING"
        )

    # 2. The per-staff grants.
    op.execute(CREATE_STAFF_PERMISSIONS)

    # 3. The single Owner. The table is created empty: a migration never
    #    designates the Owner. The `designate_owner` command writes the row.
    op.execute(CREATE_OWNER_HOLDER)

    # 4. The database-level guard on a second super_admin.
    op.execute(GUARD_SINGLE_SUPER_ADMIN)
    op.execute(CREATE_TRIGGER_SINGLE_SUPER_ADMIN)

    # 5. A suspended staff status. The existing rows are not touched: only the
    #    list of allowed values grows.
    op.execute("ALTER TABLE staff_users DROP CONSTRAINT IF EXISTS ck_staff_users_status_valid")
    op.execute(
        "ALTER TABLE staff_users ADD CONSTRAINT ck_staff_users_status_valid "
        "CHECK (status IN ('active', 'suspended', 'disabled'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE staff_users DROP CONSTRAINT IF EXISTS ck_staff_users_status_valid")
    op.execute(
        "ALTER TABLE staff_users ADD CONSTRAINT ck_staff_users_status_valid "
        "CHECK (status IN ('active', 'disabled'))"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_staff_user_roles_single_super_admin ON staff_user_roles")
    op.execute("DROP FUNCTION IF EXISTS asala_guard_single_super_admin()")
    op.execute("DROP TABLE IF EXISTS asala_owner_holder")
    op.execute("DROP TABLE IF EXISTS staff_permissions")
    # The permission rows are removed only when nothing refers to them.
    op.execute("DELETE FROM permissions WHERE code IN (" + ", ".join(f"'{code}'" for code in PERMISSION_CODES) + ")")
