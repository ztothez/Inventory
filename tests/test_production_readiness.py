from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.config import get_settings
from app.core.migrations import apply_sqlite_migrations
from app.main import app


AUTH_HEADER = {
    "Authorization": "Basic "
    + base64.b64encode(b"tester:testing-password-123").decode("ascii")
}


def test_healthz_checks_database() -> None:
    with TestClient(app) as client:
        response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_multipart_import_accepts_form_csrf_token() -> None:
    with TestClient(app) as client:
        form_response = client.get("/imports/lst", headers=AUTH_HEADER)
        token = form_response.cookies["csrf_token"]

        response = client.post(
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


def test_inventory_csv_export_requires_auth_and_returns_csv() -> None:
    with TestClient(app) as client:
        unauthenticated = client.get("/inventory/export.csv")
        assert unauthenticated.status_code == 401

        response = client.get("/inventory/export.csv", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines()[0].startswith("code,description")


def test_transactions_csv_export_returns_csv() -> None:
    with TestClient(app) as client:
        response = client.get("/transactions/export.csv", headers=AUTH_HEADER)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines()[0].startswith("created_at,material_code")


def test_dashboard_renders_kpis_and_low_stock() -> None:
    with TestClient(app) as client:
        response = client.get("/dashboard", headers=AUTH_HEADER)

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
