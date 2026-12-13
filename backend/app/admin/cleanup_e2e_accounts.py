"""Clean up the staff accounts the browser journey creates.

Run with:  python -m app.admin.cleanup_e2e_accounts

The browser journey (`frontend/e2e/adminStaff.e2e.mjs`) creates a staff account
for every run, named `browser-<digits>@example.com`. Without a cleanup those
rows pile up in the local database. This command puts them out of the way.

It is deliberately narrow. It refuses to run against anything that is not a
disposable local database, and it only ever touches the accounts that the
journey itself created:

* the database is checked by `app.admin.db_guard`, so the production Neon
  database is refused, as is a pooled host, as is `ASALA_APP_ENV=production`;
* the accounts are matched by the journey's own e-mail pattern, so a real
  account can never be caught by a broad prefix match;
* the designated Owner is skipped, and so is any account that is not one of
  the journey's own;
* staff are suspended, never deleted: a staff account is a record, and the
  project never deletes one (`StaffUser` says so, and the audit log keeps the
  history).

Every change is written to the append-only audit log.
"""
import os
import re
import sys

from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.rbac import owner_staff_id
from app.config import get_settings
from app.models.identity import StaffUser

# The exact shape the journey creates: browser-<milliseconds>@example.com
JOURNEY_EMAIL_PATTERN = re.compile(r"^browser-\d{10,}@example\.com$")

# The status a cleaned-up account is given. Staff are disabled, never deleted.
CLEANUP_STATUS = "disabled"

ACTION_CLEANED = "staff.e2e_account_cleaned"


class CleanupRefused(RuntimeError):
    """The cleanup cannot be done. Nothing was changed."""


def local_target(database: str) -> str:
    """The connection URL for a named LOCAL database, taken from the app's own setting.

    The journey runs against a local scratch database, not the one
    `ASALA_DATABASE_URL` happens to name by default. This swaps the database
    name on the configured URL, so the operator does not have to repeat the
    password in the command line or in the shell history.

    The result still goes through `db_guard`, so a URL that points anywhere
    unsafe is refused there.
    """
    settings = get_settings()
    if settings.database_url is None:
        raise UnsafeDatabaseTarget(
            "Refused: ASALA_DATABASE_URL is not set, so the local database cannot be found."
        )
    raw = settings.database_url.get_secret_value()
    url = make_url(raw)
    return url.set(database=database).render_as_string(hide_password=False)


def find_journey_accounts(session: Session) -> list[StaffUser]:
    """The accounts the browser journey created, and nothing else."""
    owner_id = owner_staff_id(session)
    found: list[StaffUser] = []
    for staff in session.scalars(select(StaffUser).order_by(StaffUser.created_at)):
        if not JOURNEY_EMAIL_PATTERN.match(staff.email or ""):
            continue
        # The Owner is never a journey account, but it is never touched either.
        if owner_id is not None and staff.id == owner_id:
            continue
        found.append(staff)
    return found


def cleanup_accounts(session: Session, *, dry_run: bool = False) -> list[StaffUser]:
    """Suspend every journey account. Returns the accounts that were touched.

    With `dry_run` the accounts are only listed; nothing is written.
    """
    targets = find_journey_accounts(session)
    if dry_run:
        return targets

    for staff in targets:
        before = {"status": staff.status}
        staff.status = CLEANUP_STATUS
        write_audit_log(
            session,
            action=ACTION_CLEANED,
            entity_type="staff_user",
            actor_type="system",
            entity_id=staff.id,
            before=before,
            after={"status": CLEANUP_STATUS, "reason": "e2e journey account"},
        )
    session.commit()
    return targets


def main() -> int:
    dry_run = "--dry-run" in sys.argv[1:]
    arguments = sys.argv[1:]
    unknown = [
        arg
        for arg in arguments
        if arg not in ("--dry-run", "--confirm") and not arg.startswith("--database=")
    ]
    if unknown:
        print(
            "Usage: python -m app.admin.cleanup_e2e_accounts [--dry-run] [--confirm] "
            "[--database=<name>]"
        )
        return 1

    try:
        database = next(
            (arg.split("=", 1)[1] for arg in arguments if arg.startswith("--database=")),
            None,
        )
        if database:
            # The named local database is checked by the same guard as every
            # other target, so it is refused when it is not provably safe.
            os.environ["ASALA_ADMIN_BOOTSTRAP_DATABASE_URL"] = local_target(database)
            os.environ["ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE"] = database
            get_settings.cache_clear()
        url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1

    try:
        print(f"The only database this command may write to is below ({describe_target(url)}).")
        with Session(engine) as session:
            targets = find_journey_accounts(session)
            if not targets:
                print("No journey accounts were found. Nothing to do.")
                return 0

            print(f"{len(targets)} journey account(s) were found:")
            for staff in targets:
                print(f"  - {staff.email} (status: {staff.status})")

            if dry_run:
                print("Dry run: nothing was changed.")
                return 0

            print("They will be suspended, not deleted. The audit log keeps the history.")
            if "--confirm" not in sys.argv[1:]:
                print("Cancelled. Nothing was changed. Pass --confirm to do it.")
                return 1

            cleaned = cleanup_accounts(session)
        print(f"{len(cleaned)} journey account(s) were suspended.")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
