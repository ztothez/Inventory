# Pipe Production & Inventory Sync System

A production-floor inventory system for metal tube/pipe cutting workshops. It links work orders to raw-material stock so that completing a job automatically deducts stock bars, returns reusable remnants, and writes a full audit trail instead of error-prone spreadsheet tracking.

Built with FastAPI, SQLAlchemy, and server-rendered Jinja2 templates. No frontend framework, no build step: one process, one SQLite file, deployable on any small VM.

## Features

- **Work order queue**: prioritized open queue with search, pagination, and one-click start/complete/cancel actions.
- **Stock reservation**: creating a work order reserves the theoretical number of stock bars; editing or cancelling adjusts the reservation automatically.
- **Job completion flow**: record bars pulled, scrap length, and reusable remnant returned; stock and audit trail update in one transaction.
- **Low-stock alerts & reorder suggestions**: dashboard flags materials at or below their reorder threshold and suggests an order quantity.
- **Dashboard KPIs**: open/in-progress/completed counts, per-customer consumption totals, scrap and leftover tracking.
- **`.lst` file import**: batch-import work orders from laser/saw machine `.lst` files with a review step before commit.
- **CSV exports**: inventory levels and full transaction history export for reporting and ERP hand-off.
- **Full audit trail**: every stock change (reserve, consume, adjust, return) is logged with reason and actor.
- **Customer management**: customer registry with archive/unarchive, linked to work orders and dashboard filters.

## Screenshots

| Work orders | Dashboard |
|---|---|
| ![Work orders](docs/screenshots/work-orders.png) | ![Dashboard](docs/screenshots/dashboard.png) |

| Inventory | Materials |
|---|---|
| ![Inventory](docs/screenshots/inventory.png) | ![Materials](docs/screenshots/materials.png) |

| Transactions | Customers |
|---|---|
| ![Transactions](docs/screenshots/transactions.png) | ![Customers](docs/screenshots/customers.png) |

## Security

- HTTP Basic authentication (enforced automatically in production, minimum 16-character password).
- CSRF protection with double-submit cookie on all mutating requests, including multipart uploads.
- Security headers: CSP, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, HSTS in production.
- Trusted-host validation: wildcard hosts rejected in production.
- API docs and demo seeding disabled by default in production.
- Upload limits on `.lst` import (file count, file size, row count).
- Per-user database-backed authentication with PBKDF2 password hashes, active-user flags, and role checks (`viewer`, `operator`, `admin`).
- Structured JSON request logging, request IDs, and Prometheus-style `/metrics` endpoint.
- CI gates for tests, compile checks, shell syntax, dependency vulnerability scanning, and static security scanning.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
SEED_DEMO_DATA=true uvicorn app.main:app --reload
```

Open:

- `http://127.0.0.1:8000/`: work order queue
- `http://127.0.0.1:8000/dashboard`: KPIs and low-stock alerts
- `http://127.0.0.1:8000/inventory`: stock levels and quick adjustments
- `http://127.0.0.1:8000/transactions`: audit trail
- `http://127.0.0.1:8000/healthz`: health check

Demo data (generic sample customers and materials) is seeded on first start when `SEED_DEMO_DATA=true`.

## Domain workflow

1. Configure each material with its stock bar length (e.g. `6000` mm or `9800` mm) and a reorder threshold.
2. Plan each work order by `pieces needed` × `cut length per piece`; the system computes theoretical bars and reserves stock.
3. On completion, enter `bars pulled`, `scrap length`, and `reusable remnant returned`. Stock is deducted, the remnant is credited back, and everything is written to the transaction log.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The suite covers inventory/reservation service logic, completion edge cases (remnant return with concurrent reservations), CSRF handling for multipart uploads, CSV exports, production settings validation, and SQLite forward-migrations.

## Production

```bash
export APP_ENV=production
export APP_BASIC_AUTH_USERNAME='admin'
export APP_BASIC_AUTH_PASSWORD='replace-with-a-strong-password'   # min 16 chars
export ALLOWED_HOSTS='inventory.example.com'
export SEED_DEMO_DATA=false
export ENABLE_DOCS=false
export CSRF_COOKIE_SECURE=true
```

See [DEPLOYMENT.md](DEPLOYMENT.md) for a full systemd + nginx setup, and [USER_GUIDE.md](USER_GUIDE.md) for operator instructions.

## Enterprise-Grade-Level Readiness

This project is built as an internal production application with enterprise-grade engineering signals: deterministic dependency pins, role-aware per-user auth, Alembic migration baseline, PostgreSQL driver support, request observability, hardened production config validation, backup integrity checks, and CI/security scanning. It is still scoped as a single-service inventory app rather than a multi-tenant SaaS platform.

## Architecture

```text
app/
  main.py              # routes (server-rendered pages + CSV exports)
  core/
    config.py          # env-driven settings with production validation
    database.py        # SQLAlchemy engine/session, SQLite pragmas
    migrations.py      # lightweight forward-only SQLite migrations
    observability.py   # JSON request logs and Prometheus-style metrics
    security.py        # basic auth, CSRF, security headers
  models/              # Material, WorkOrder, Customer, InventoryTransaction, JobConsumption
  services/            # reservation, completion, inventory, .lst parsing
  templates/           # Jinja2 pages
  static/              # tokens.css (design tokens) + styles.css (components)
```

Design tokens live in `app/static/tokens.css`, separated from component styles so the theme can be swapped without touching layout.
