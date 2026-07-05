# Deployment Guide

This guide is for an internal-only production deployment.

## Intended Deployment Model

- Internal company network only
- Single application instance
- SQLite database on local disk
- `nginx` reverse proxy in front of `uvicorn`
- Linux server managed by `systemd`
- HTTPS/TLS at the reverse proxy when running with `APP_ENV=production`

## Scope Boundary

Included in this delivery:
- Application code
- Example production configuration
- `systemd` service file
- `nginx` reverse proxy config
- Backup script example
- Operator usage guide

Client-managed infrastructure:
- Server or VM provisioning
- Internal hostname or IP assignment
- Firewall or VPN policy
- TLS certificate management
- Backup retention policy
- User access policy

## Directory Layout

Recommended install layout:

```text
/opt/pipe-system/
├── appsrc/          # application code
├── data/            # SQLite database
└── backups/         # database backups
```

## Step 1: Create Linux User

```bash
sudo adduser --system --group --home /opt/pipe-system pipeapp
sudo mkdir -p /opt/pipe-system
sudo chown -R pipeapp:pipeapp /opt/pipe-system
```

## Step 2: Copy Application Code

Copy this project into:

```text
/opt/pipe-system/appsrc
```

## Step 3: Install Packages

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip nginx sqlite3
```

## Step 4: Create Virtual Environment

```bash
cd /opt/pipe-system/appsrc
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## Step 5: Create Data Directory

```bash
sudo mkdir -p /opt/pipe-system/data /opt/pipe-system/backups
sudo chown -R pipeapp:pipeapp /opt/pipe-system/data /opt/pipe-system/backups
sudo chmod 750 /opt/pipe-system/data /opt/pipe-system/backups
```

## Step 6: Create Environment File

Create:

```text
/etc/pipe-system.env
```

Example:

```bash
APP_ENV=production
APP_BASIC_AUTH_USERNAME=admin
APP_BASIC_AUTH_PASSWORD=replace-with-a-long-random-password
ALLOWED_HOSTS=pipe.internal.local,10.10.0.25
SEED_DEMO_DATA=false
ENABLE_DOCS=false
CSRF_COOKIE_SECURE=true
DATABASE_URL=sqlite:////opt/pipe-system/data/pipe_system.db
```

Use a generated password of at least 16 characters. `ALLOWED_HOSTS` must contain the exact internal DNS name or IP users will open in the browser.

The application refuses to start in production unless `CSRF_COOKIE_SECURE=true`, `ENABLE_DOCS=false`, and `SEED_DEMO_DATA=false`. Terminate TLS in nginx or another internal reverse proxy before enabling production traffic.

## Step 7: Test Startup Once

```bash
cd /opt/pipe-system/appsrc
source .venv/bin/activate
set -a
source /etc/pipe-system.env
set +a
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1
```

Open from the server or through SSH tunnel:

```text
http://127.0.0.1:8000
```

Health check:

```bash
curl http://127.0.0.1:8000/healthz
```

Authenticated metrics endpoint:

```bash
curl -u "$APP_BASIC_AUTH_USERNAME:$APP_BASIC_AUTH_PASSWORD" http://127.0.0.1:8000/metrics
```

Stop it after confirming the app starts.

## Step 8: Install the Systemd Service

Copy `deploy/pipe-system.service` to:

```text
/etc/systemd/system/pipe-system.service
```

Then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now pipe-system
sudo systemctl status pipe-system
```

## Step 9: Install the Nginx Config

Copy `deploy/nginx.pipe-system.conf` to:

```text
/etc/nginx/sites-available/pipe-system
```

Enable it:

```bash
sudo ln -s /etc/nginx/sites-available/pipe-system /etc/nginx/sites-enabled/pipe-system
sudo nginx -t
sudo systemctl restart nginx
```

## Step 10: Restrict to Internal Use

Recommended options:

- office LAN only
- VPN-only access
- private reverse proxy

Do not expose the app publicly without additional work.

For production, terminate TLS in nginx or another internal reverse proxy. Keep `APP_ENV=production`, `ENABLE_DOCS=false`, and `CSRF_COOKIE_SECURE=true`.

## Step 11: Enable Backups

Copy `scripts/backup_pipe_system.sh` to:

```text
/usr/local/bin/backup_pipe_system.sh
```

Example cron:

```cron
0 2 * * * /usr/local/bin/backup_pipe_system.sh
```

The backup script uses SQLite's online backup command so it is safe while the app is running. Periodically restore a backup to a test path to confirm recoverability.

## Pre-Deployment Validation

Run this before handover and after server changes:

```bash
cd /opt/pipe-system/appsrc
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m py_compile app/main.py app/core/*.py app/models/*.py app/services/*.py
pytest
alembic upgrade head
sudo nginx -t
systemctl status pipe-system --no-pager
curl -fsS http://127.0.0.1:8000/healthz
```

## PostgreSQL Option

SQLite is suitable for the default single-instance internal deployment. For a managed database, set `DATABASE_URL` to a PostgreSQL URL, for example:

```bash
DATABASE_URL=postgresql+psycopg://pipeapp:change-me@db.internal.local:5432/pipe_system
```

Run `alembic upgrade head` during deployment before starting the service. Keep `DATABASE_URL` out of source control and rotate credentials through your infrastructure secret store.

## Step 12: First Client Setup

After deployment, create:

- materials with stock bar length such as `6000` or `9800`
- current stock bars
- reorder threshold
- work orders with pieces and cut length

## Operating Assumptions

- Single process deployment only while using SQLite
- Internal-only use
- Per-user HTTP Basic credentials backed by hashed database users and roles
- Bootstrap admin comes from environment and is materialized as a hashed database user
- Daily SQLite backup
- No public internet exposure without adding stronger identity, rate limiting, and monitoring

## Not Included In This Delivery

- Public internet exposure
- SSO/OIDC/SAML integration
- ERP sync
- High-availability deployment
- Managed PostgreSQL operations runbook
- Managed monitoring stack
