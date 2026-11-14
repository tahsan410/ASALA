# ASALA

E-commerce and business-management platform for the ASALA brand.
Built to run on free-tier infrastructure first, with a documented path to paid hosting.

## Planned layout

- `frontend/` - customer website and admin dashboard (React, TypeScript, Tailwind)
- `backend/` - API (FastAPI, SQLAlchemy, Alembic, PostgreSQL)
- `docs/` - decisions, costing method, backup and restore, migration, free-tier limits
- `.github/workflows/` - automated checks and backups

## Rules

- Never commit passwords, API keys, tokens, private keys, database dumps or customer data.
- Secrets live only in hosting dashboards and GitHub Actions Secrets.
- Colors, logo and storefront layout follow the approved decisions in `docs/DECISIONS.md`.
