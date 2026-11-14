"""Run with: python -m app.check_db"""
import sys

from app.db import check_database, redact


def main() -> int:
    try:
        check_database()
    except Exception as exc:  # noqa: BLE001 - report any failure, without secrets
        first_line = (str(exc).splitlines() or [""])[0]
        print(f"Database connection FAILED: {type(exc).__name__}: {redact(first_line)}")
        return 1
    print("Database connection OK (SELECT 1 returned 1)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
