# Enterprise-Grade-Level Readiness

This app is positioned for an internal portfolio demo as "enterprise-grade-level" software, meaning it demonstrates production engineering practices without claiming to be a regulated, multi-tenant enterprise platform.

## Implemented

- Per-user database-backed authentication with PBKDF2 password hashes.
- Role checks for read-only and mutating actions.
- Production startup refusal for unsafe flags: enabled docs, demo seed data, insecure CSRF cookies, missing hosts, wildcard hosts, or weak admin password.
- Alembic baseline migration and PostgreSQL driver support.
- Structured JSON request logs with request IDs.
- Prometheus-style `/metrics` endpoint.
- SQLite backup script with readability check, `PRAGMA quick_check`, temp file creation, and atomic move.
- GitHub Actions CI for tests, compile checks, shell syntax, dependency vulnerability scanning, and Bandit static security scanning.
- Dependabot configuration for Python and GitHub Actions updates.

## Remaining Enterprise Extensions

- SSO/SAML/OIDC integration for centralized identity.
- Per-user UI for user management and password rotation.
- External metrics/log aggregation such as Prometheus, Grafana, Loki, or OpenTelemetry.
- PostgreSQL deployment runbook with managed backups and point-in-time recovery.
- Formal disaster recovery tests and RTO/RPO targets.
- Load and concurrency testing for production sizing.
