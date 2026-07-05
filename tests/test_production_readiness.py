from __future__ import annotations

import base64
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, text

from app.core.database import Base, SessionLocal, engine
from app.core.config import get_settings
from app.core.migrations import apply_sqlite_migrations
from app.core.security import ensure_bootstrap_admin, hash_password
from app.main import app
from app.models import AppUser


AUTH_HEADER = {
    "Authorization": "Basic "
    + base64.b64encode(b"tester:testing-password-123").decode("ascii")
}


def asgi_client() -> httpx.AsyncClient:
    apply_sqlite_migrations(engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_bootstrap_admin(db)
    finally:
        db.close()
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
    )


@pytest.mark.anyio
async def test_healthz_checks_database() -> None:
    async with asgi_client() as client:
        response = await client.get("/healthz", headers={"x-request-id": "test-request-1"})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"] == "test-request-1"


@pytest.mark.anyio
async def test_metrics_requires_auth_and_exposes_request_counters() -> None:
    async with asgi_client() as client:
        unauthenticated = await client.get("/metrics")
        response = await client.get("/metrics", headers=AUTH_HEADER)

    assert unauthenticated.status_code == 401
    assert response.status_code == 200
    assert "pipe_system_http_requests_total" in response.text
    assert 'path="/metrics"' in response.text


@pytest.mark.anyio
async def test_multipart_import_accepts_form_csrf_token() -> None:
    async with asgi_client() as client:
        form_response = await client.get("/imports/lst", headers=AUTH_HEADER)
        token = form_response.cookies["csrf_token"]

        response = await client.post(
            "/imports/lst/parse",
            headers=AUTH_HEADER,
            data={"csrf_token": token},
            files=[
                (
                    "files",
                    (
                        "ITM-TEST.lst",
                        b"MSG('PART DIMENSIONS : 1200 X 40 X 40 X 3')\n"
                        b"DA,1,'INTERNAL_DATA',101,1,'00 : 01 : 02 [h:min:s]'\n"
                        b"* '1.4301'\n",
                        "text/plain",
                    ),
                )
            ],
        )

    assert response.status_code == 200
    assert "ITM-TEST" in response.text


@pytest.mark.anyio
async def test_inventory_csv_export_requires_auth_and_returns_csv() -> None:
    async with asgi_client() as client:
        unauthenticated = await client.get("/inventory/export.csv")
        assert unauthenticated.status_code == 401

        response = await client.get("/inventory/export.csv", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines()[0].startswith("code,description")


@pytest.mark.anyio
async def test_viewer_role_cannot_mutate_inventory() -> None:
    db = SessionLocal()
    try:
        user = db.query(AppUser).filter(AppUser.username == "viewer").first()
        if user is None:
            db.add(
                AppUser(
                    username="viewer",
                    password_hash=hash_password("viewer-password-123"),
                    role="viewer",
                    is_active=True,
                )
            )
        else:
            user.password_hash = hash_password("viewer-password-123")
            user.role = "viewer"
            user.is_active = True
        db.commit()
    finally:
        db.close()

    viewer_header = {
        "Authorization": "Basic "
        + base64.b64encode(b"viewer:viewer-password-123").decode("ascii")
    }
    async with asgi_client() as client:
        form_response = await client.get("/inventory", headers=viewer_header)
        token = form_response.cookies["csrf_token"]
        response = await client.post(
            "/inventory/adjust",
            headers=viewer_header,
            data={"csrf_token": token, "material_id": "1", "delta": "1", "reason": "test"},
        )

    assert form_response.status_code == 200
    assert response.status_code == 403


@pytest.mark.anyio
async def test_transactions_csv_export_returns_csv() -> None:
    async with asgi_client() as client:
        response = await client.get("/transactions/export.csv", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines()[0].startswith("created_at,material_code")


@pytest.mark.anyio
async def test_dashboard_renders_kpis_and_low_stock() -> None:
    async with asgi_client() as client:
        response = await client.get("/dashboard", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert "Pending" in response.text
    assert "Low-stock materials" in response.text


def test_production_requires_explicit_allowed_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_BASIC_AUTH_USERNAME", "admin")
    monkeypatch.setenv("APP_BASIC_AUTH_PASSWORD", "0123456789abcdef")
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)

    with pytest.raises(RuntimeError, match="ALLOWED_HOSTS"):
        get_settings()

    get_settings.cache_clear()


def test_work_order_recreation_migration_preserves_rows_with_explicit_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite3"
    engine = create_engine(f"sqlite:///{db_path}")

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE materials (
                    id INTEGER PRIMARY KEY,
                    code VARCHAR NOT NULL UNIQUE,
                    description VARCHAR NOT NULL,
                    dimensions VARCHAR NOT NULL,
                    standard_length_mm INTEGER NOT NULL,
                    stock_quantity FLOAT NOT NULL DEFAULT 0,
                    reorder_threshold FLOAT NOT NULL DEFAULT 0,
                    location VARCHAR
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE work_orders (
                    id INTEGER PRIMARY KEY,
                    work_order_number VARCHAR NOT NULL UNIQUE,
                    product VARCHAR NOT NULL,
                    part VARCHAR NOT NULL,
                    required_quantity FLOAT NOT NULL,
                    status VARCHAR NOT NULL DEFAULT 'pending',
                    material_id INTEGER NOT NULL REFERENCES materials(id),
                    customer VARCHAR NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT (CURRENT_TIMESTAMP)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO materials (
                    id, code, description, dimensions, standard_length_mm, stock_quantity, reorder_threshold
                )
                VALUES (1, 'PIPE-1', 'Pipe', '40 X 40 X 3', 6000, 5, 1)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO work_orders (
                    id, work_order_number, product, part, required_quantity, status, material_id, customer
                )
                VALUES (1, 'WO-1', 'Frame', 'Tube', 2.5, 'pending', 1, 'Client')
                """
            )
        )

    apply_sqlite_migrations(engine)

    with engine.connect() as conn:
        columns = {row[1]: row for row in conn.execute(text("PRAGMA table_info(work_orders)")).all()}
        row = conn.execute(text("SELECT work_order_number, customer, material_id FROM work_orders")).one()

    assert columns["customer"][3] == 0
    assert columns["material_id"][3] == 0
    assert row == ("WO-1", "Client", 1)
