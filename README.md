# ASALA

E-commerce and business-management platform for the ASALA brand.
Built to run on free-tier infrastructure first, with a documented path to paid hosting.

## Planned layout

- `frontend/` - customer website and admin dashboard (React, TypeScript, Tailwind)
- `backend/` - API (FastAPI, SQLAlchemy, Alembic, PostgreSQL)
- `docs/` - decisions, costing method, migration, free-tier limits, and the backup specification in `docs/BACKUP_OPERATIONS.md`
- `.github/workflows/` - automated checks

## Rules

- Never commit passwords, API keys, tokens, private keys, database dumps or customer data.
- Secrets live only in hosting dashboards and GitHub Actions Secrets.
- Colors, logo and storefront layout follow the approved decisions in `docs/DECISIONS.md`.

## Backups

Encrypted database backups to Dropbox are planned but not implemented. Production data must not be treated as recoverable until backup and restore testing is complete. See `docs/BACKUP_OPERATIONS.md`.
